"""/api/v2 reads for the redesigned app. Each endpoint calls the existing v1
code and adds what the app is missing; v1 itself is not changed.

A missing figure is null, never a default."""

import hashlib
import json
import logging
import math
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date as date_type, datetime, timedelta, timezone
from functools import lru_cache
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from core.auth import get_current_user
from core.roles import participant_statuses, require_admin, require_coordinator
from core.supabase import get_supabase, fetch_all_rows
from models.schemas import MealSlot, OnDemandReplacementRequest, SwapResponse
from routers import daily as daily_v1
from routers import kpi as kpi_v1
from routers import recall as recall_v1
from routers import recipes as recipes_v1
from routers.v2_reading import reading_model
from services import photo_meals, plan_log
from services.replacement import _fetch_current_quantities, request_swap

router = APIRouter()

logger = logging.getLogger("backend.routers.v2_app")

_SHORT_NAME_LIMIT = 500

_IST = timezone(timedelta(hours=5, minutes=30))

_KJ_PER_KCAL = 4.184


def _positive(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _text(value) -> Optional[str]:
    text = str(value).strip() if value is not None else ""
    return text if text.lower() not in ("", "nan", "none") else None


def short_names(sb, codes: list) -> dict:
    """Recipe_Code -> short name, for the codes that have one. A database without
    the column yet gives none, so that the pages carrying it still load."""
    codes = sorted({c for c in codes if c})
    if not codes:
        return {}
    try:
        rows = sb.table("Recipe").select('Recipe_Code, "Short_Name"').in_("Recipe_Code", codes).execute().data or []
    except Exception:
        logger.warning("Could not read recipe short names", exc_info=True)
        return {}
    return {r["Recipe_Code"]: name for r in rows if (name := _text(r.get("Short_Name")))}


def recipe_facts(sb, codes: list) -> dict:
    """Recipe_Code -> energy of one full portion, and its unit and portion."""
    codes = list({c for c in codes if c})
    if not codes:
        return {}
    recipes = sb.table("Recipe").select("Recipe_Code, Energy_ENERC_KJ").in_("Recipe_Code", codes).execute().data or []
    tags = sb.table("RecipeTagging").select("*").in_("Recipe_Code", codes).execute().data or []
    energy = {r["Recipe_Code"]: _positive(r.get("Energy_ENERC_KJ")) for r in recipes}
    tag_map = {t["Recipe_Code"]: t for t in tags}
    facts = {}
    for code in codes:
        tag = tag_map.get(code, {})
        kj = energy.get(code)
        facts[code] = {
            "description": _text(tag.get("Portion description")),
            "unit": _text(tag.get("Description")),
            "portion": _positive(tag.get("Portion")),
            "portion_weight_g": _positive(tag.get("Portion weight (g)")),
            "energy_kcal": kj / _KJ_PER_KCAL if kj else None,
        }
    return facts


def _kcal_for_amount(facts: dict, code: str, quantity: Optional[float]) -> Optional[float]:
    """kcal for an absolute amount in the recipe's own unit (the proportion itself
    when the recipe has no Portion)."""
    fact = facts.get(code) or {}
    full = fact.get("energy_kcal")
    if full is None or quantity is None:
        return None
    return full * (quantity / (fact.get("portion") or 1.0))


# ─── Swaps ────────────────────────────────────────────────────────────────────

@router.post("/plan/replacements/request", response_model=SwapResponse, tags=["plan"])
def request_replacement_v2(
    body: OnDemandReplacementRequest,
    user_id: str = Depends(get_current_user),
):
    """v1's swap request. A refusal says why in `message` and lists swaps that
    would be accepted; send an alternative's recipe codes back with the same
    original_recipe_codes to make it."""
    if not body.recipe_codes:
        raise HTTPException(status_code=400, detail="recipe_codes must not be empty")
    return request_swap(
        user_id=user_id, date=body.date, meal_slot=body.meal_slot,
        recipe_codes=body.recipe_codes, original_recipe_codes=body.original_recipe_codes,
    )


@router.get("/plan/replacements", tags=["plan"])
def get_replacements_v2(
    date: str = Query(..., description="YYYY-MM-DD"),
    day: int = Query(..., description="Day number 1–7"),
    meal_slot: MealSlot = Query(...),
    recipe_codes: List[str] = Query(..., description="Current combination recipe codes"),
    recipe_quantities: List[float] = Query(default=[], description="Absolute quantity for each recipe code"),
    user_id: str = Depends(get_current_user),
):
    """v1's pre-approved swaps, plus energy_kcal per item and original_kcal."""
    result = daily_v1.get_replacements(
        date=date, day=day, meal_slot=meal_slot, recipe_codes=recipe_codes,
        recipe_quantities=recipe_quantities, user_id=user_id,
    ).model_dump(mode="json")

    sb = get_supabase()
    items = [item for group in ("same_category", "new_mapping") for combo in result[group] for item in combo]
    facts = recipe_facts(sb, [i["recipe_code"] for i in items] + recipe_codes)
    names = short_names(sb, [i["recipe_code"] for i in items])
    for item in items:
        item["short_name"] = names.get(item["recipe_code"])
        kcal = _kcal_for_amount(facts, item["recipe_code"], item["quantity"])
        item["energy_kcal"] = None if kcal is None else round(kcal, 1)

    missing = recipe_codes[len(recipe_quantities):]
    planned = _fetch_current_quantities(sb, user_id, date, meal_slot, missing) if missing else {}
    amounts = [
        recipe_quantities[i] if i < len(recipe_quantities) else planned.get(code)
        for i, code in enumerate(recipe_codes)
    ]
    kcals = [_kcal_for_amount(facts, code, amount) for code, amount in zip(recipe_codes, amounts)]
    result["original_kcal"] = None if any(k is None for k in kcals) else round(sum(kcals), 1)
    return result


# ─── Recipes ──────────────────────────────────────────────────────────────────

def _with_facts(sb, page: dict) -> dict:
    codes = [r.get("Recipe_Code") for r in page["recipes"]]
    facts = recipe_facts(sb, codes)
    names = short_names(sb, codes)
    recipes = []
    for row in page["recipes"]:
        fact = facts.get(row.get("Recipe_Code"), {})
        kcal = fact.get("energy_kcal")
        recipes.append({
            "recipe_code": row.get("Recipe_Code"),
            "recipe_name": row.get("Recipe_Name"),
            "short_name": names.get(row.get("Recipe_Code")),
            # The other name that found this recipe, when the title does not show why.
            "matched_name": row.get("matched_name"),
            "recipe_category": row.get("Recipe_Category"),
            "description": fact.get("description"),
            "unit": fact.get("unit"),
            "portion": fact.get("portion"),
            "portion_weight_g": fact.get("portion_weight_g"),
            "energy_kcal": None if kcal is None else round(kcal, 1),
        })
    return {**page, "recipes": recipes}


def _category_codes(sb, category: Optional[str]) -> Optional[list]:
    """A main code ("D1") means all its subcategories; a subcategory code, itself."""
    code = (category or "").strip().upper()
    if not code:
        return None
    rows = sb.table("SubCategory").select("Code").eq("MainCategoryCode", code).execute().data or []
    return [r["Code"] for r in rows] or [code]


@router.get("/recipes/categories", tags=["recipes"])
def get_recipe_categories(_user_id: str = Depends(get_current_user)):
    """Main categories and their subcategories that have recipes, each with its
    count and one recipe to take a picture from."""
    sb = get_supabase()
    excluded = recipes_v1._excluded_duplicate_codes(sb)
    relevance = {}
    for r in fetch_all_rows(lambda: (
        sb.table("Recipe_order").select('Recipe_Code, "Relevance order"').order("Recipe_Code")
    )):
        order = _positive(r.get("Relevance order"))
        if order is not None:
            relevance[r["Recipe_Code"]] = order

    members: dict = {}
    for r in fetch_all_rows(lambda: sb.table("Recipe").select("Recipe_Code, Recipe_Category").order("Recipe_Code")):
        if r["Recipe_Code"] not in excluded:
            members.setdefault(r.get("Recipe_Category"), []).append(r["Recipe_Code"])

    def _entry(code: str, name: Optional[str], recipe_codes: list) -> dict:
        return {
            "code": code,
            "name": _text(name) or code,
            "count": len(recipe_codes),
            "sample_recipe_code": min(recipe_codes, key=lambda c: (relevance.get(c, math.inf), c)),
        }

    names = {r["Code"]: r.get("Category") for r in sb.table("MainCategory").select("Code, Category").execute().data or []}
    groups: dict = {}
    for r in sb.table("SubCategory").select("Code, SubCategory, MainCategoryCode").order("Code").execute().data or []:
        if members.get(r["Code"]) and r.get("MainCategoryCode"):
            groups.setdefault(r["MainCategoryCode"], []).append(r)

    return {"categories": [
        {
            **_entry(main, names.get(main), [c for s in subs for c in members[s["Code"]]]),
            "subcategories": [_entry(s["Code"], s.get("SubCategory"), members[s["Code"]]) for s in subs],
        }
        for main, subs in sorted(groups.items())
    ]}


@router.get("/recipes", tags=["recipes"])
def get_recipes_v2(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None),
    meal_slot: Optional[str] = Query(None),
    category: Optional[str] = Query(None, description="Main (D1) or subcategory (D1A) code"),
    _user_id: str = Depends(get_current_user),
):
    sb = get_supabase()
    return _with_facts(sb, recipes_v1._search_and_paginate(
        sb, search, meal_slot, page, page_size, _category_codes(sb, category),
    ))


@router.get("/recipes/search", tags=["recipes"])
def search_recipes_v2(
    q: str = Query(..., min_length=1),
    meal_slot: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    category: Optional[str] = Query(None, description="Main (D1) or subcategory (D1A) code"),
    _user_id: str = Depends(get_current_user),
):
    sb = get_supabase()
    return _with_facts(sb, recipes_v1._search_and_paginate(
        sb, q, meal_slot, page, page_size, _category_codes(sb, category),
    ))


@router.get("/recipes/short-names", tags=["recipes"])
def get_short_names(
    codes: List[str] = Query(..., description="Recipe codes, comma-separated or repeated"),
    _user_id: str = Depends(get_current_user),
):
    """Short names for any recipe codes, such as those on the plan and the food
    log. A code with no short name is left out."""
    wanted = {c.strip() for value in codes for c in value.split(",") if c.strip()}
    if len(wanted) > _SHORT_NAME_LIMIT:
        raise HTTPException(status_code=400, detail=f"At most {_SHORT_NAME_LIMIT} recipe codes per request")
    return {"short_names": short_names(get_supabase(), list(wanted))}


def _amount(value) -> Optional[float]:
    """A nutrient figure. Unlike _positive, zero is a real value."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _rounded(value: Optional[float], digits: int) -> Optional[float]:
    return None if value is None else round(value, digits)


@router.get("/recipes/{recipe_code}/facts", tags=["recipes"])
def get_recipe_nutrition(recipe_code: str, _user_id: str = Depends(get_current_user)):
    """Energy, macros and Glycemic Load of one full portion. GL is GI_Avg x
    carbohydrate / 100 with the recipe's subcategory GI; there is no default GI."""
    sb = get_supabase()
    rows = sb.table("Recipe").select(
        "Recipe_Code, Recipe_Category, Energy_ENERC_KJ, Protein_PROTCNT_g, Carbohydrate_g, TotalFat_FATCE_g"
    ).eq("Recipe_Code", recipe_code).execute().data or []
    if not rows:
        raise HTTPException(status_code=404, detail=f"Recipe '{recipe_code}' not found")
    recipe = rows[0]

    gi = None
    if recipe.get("Recipe_Category"):
        gi_rows = sb.table("SubCategory_foods_GI_GL").select("GI_Avg").eq(
            "Code", recipe["Recipe_Category"]
        ).execute().data or []
        gi = _amount(gi_rows[0].get("GI_Avg")) if gi_rows else None

    kj = _amount(recipe.get("Energy_ENERC_KJ"))
    carbs = _amount(recipe.get("Carbohydrate_g"))
    return {
        "recipe_code": recipe["Recipe_Code"],
        "short_name": short_names(sb, [recipe_code]).get(recipe_code),
        "energy_kcal": _rounded(None if kj is None else kj / _KJ_PER_KCAL, 1),
        "protein_g": _rounded(_amount(recipe.get("Protein_PROTCNT_g")), 2),
        "carbs_g": _rounded(carbs, 2),
        "fat_g": _rounded(_amount(recipe.get("TotalFat_FATCE_g")), 2),
        "gl": _rounded(None if gi is None or carbs is None else gi * carbs / 100, 2),
    }


# ─── Logging days ─────────────────────────────────────────────────────────────

_TIMINGS_TO_SLOT = {"breakfast": "breakfast", "lunch": "lunch", "dinner": "dinner", "snack": "snacks", "snacks": "snacks"}


def _norm(value) -> str:
    return str(value or "").strip().lower()


@router.get("/kpi/logging-days", tags=["kpi"])
def get_logging_days(
    days: int = Query(14, ge=1, le=90),
    user_id: str = Depends(get_current_user),
):
    """Per day, for the `days` days ending yesterday: planned slots, and how many
    of those have any DietRecall row (as build_recipe_compliance counts it).
    days_logged counts days with any DietRecall row at all."""
    end = date_type.today() - timedelta(days=1)
    dates = [str(end - timedelta(days=n)) for n in range(days - 1, -1, -1)]
    sb = get_supabase()

    def _rows(table: str, columns: str):
        return fetch_all_rows(lambda: (
            sb.table(table).select(columns).eq("user_id", user_id)
            .gte("Date", dates[0]).lte("Date", dates[-1])
        ))

    planned: dict = {d: set() for d in dates}
    for r in _rows("RecommendationsBackup", "Date, Timings, Food_Name_desc"):
        d, slot = str(r.get("Date"))[:10], _TIMINGS_TO_SLOT.get(_norm(r.get("Timings")))
        if d in planned and slot and r.get("Food_Name_desc"):
            planned[d].add(slot)

    logged: dict = {d: set() for d in dates}
    for r in _rows("DietRecall", "Date, meal_slot"):
        d = str(r.get("Date"))[:10]
        if d in logged:
            logged[d].add(_norm(r.get("meal_slot")))

    return {
        "days": [
            {"date": d, "planned_slots": len(planned[d]), "logged_slots": len(planned[d] & logged[d])}
            for d in dates
        ],
        "days_logged": sum(1 for d in dates if logged[d]),
    }


@router.get("/kpi/light", tags=["kpi"])
def get_kpi_light(
    plan_date: Optional[date_type] = Query(None, description="YYYY-MM-DD, defaults to today"),
    user_id: str = Depends(get_current_user),
):
    """The parts of GET /kpi the app reads, under the same names and with the
    same numbers, plus days_logged from /kpi/logging-days?days=14."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        logging_days = pool.submit(get_logging_days, days=14, user_id=user_id)
        summary = kpi_v1.build_light_summary(user_id, str(plan_date or date_type.today()))
    summary["days_logged"] = logging_days.result()["days_logged"]
    return summary


# ─── What has changed since the app last looked ──────────────────────────────

_SYNC_DAYS = 14


@router.get("/changes", tags=["sync"])
def get_changes(
    today: Optional[date_type] = Query(None, description="The phone's date; defaults to today in India"),
    user_id: str = Depends(get_current_user),
):
    """A cheap check for an app that keeps its data on the phone. `plans` names
    the plan serving each of the next 14 days. `log` has a value for each of the
    last 14 days that changes whenever anything logged that day does: added,
    edited, removed or reviewed by staff."""
    today = today or datetime.now(_IST).date()
    ahead = [str(today + timedelta(days=n)) for n in range(_SYNC_DAYS)]
    behind = [str(today - timedelta(days=n)) for n in range(_SYNC_DAYS - 1, -1, -1)]
    sb = get_supabase()

    plans: dict = {}
    for r in sorted(
        fetch_all_rows(lambda: (
            sb.table("Recommendation").select("Pkey, Date, plan_id").eq("user_id", user_id)
            .gte("Date", ahead[0]).lte("Date", ahead[-1]).order("Pkey")
        )),
        key=lambda r: r.get("Pkey") or 0,
    ):
        plans[str(r.get("Date"))[:10]] = r.get("plan_id")   # newest row wins, as /plan/daily does

    rows = fetch_all_rows(lambda: (
        sb.table("DietRecall").select("*").eq("user_id", user_id)
        .gte("Date", behind[0]).lte("Date", behind[-1]).order("ID")
    ))
    meals = {
        m["recall_id"]: m
        for m in fetch_all_rows(lambda: (
            sb.table("PhotoMeal").select("*").eq("user_id", user_id).order("recall_id")
        ))
    }
    ids = [r["ID"] for r in rows if r.get("ID")]
    reviews: dict = {}
    for start in range(0, len(ids), 100):
        for r in (
            sb.table("MealImageReview").select("diet_recall_id, review_status")
            .in_("diet_recall_id", ids[start:start + 100]).execute().data or []
        ):
            reviews.setdefault(r["diet_recall_id"], []).append(str(r.get("review_status")))

    by_day: dict = {d: [] for d in behind}
    for r in sorted(rows, key=lambda r: str(r.get("ID"))):
        day = str(r.get("Date"))[:10]
        if day in by_day:
            by_day[day].append([r, meals.get(r.get("ID")), sorted(reviews.get(r.get("ID"), []))])

    return {
        "today": str(today),
        "plans": {d: plans.get(d) for d in ahead},
        "log": {
            d: hashlib.sha1(json.dumps(entries, sort_keys=True, default=str).encode()).hexdigest()[:12]
            for d, entries in by_day.items()
        },
    }


# ─── Recall history ───────────────────────────────────────────────────────────

def _photo_meal_fields(meal: dict, rows: dict) -> dict:
    """A photo meal reads as one entry: the participant's own dishes and numbers
    until study staff confirm or change the match, then the staff's version."""
    items = photo_meals.active_items(meal)
    kcal = photo_meals.total([photo_meals.dish_kcal(i) for i in items])
    fields = {
        "food_name": ", ".join(i["name"] for i in items) or "Pending",
        "food_qty": None,
        "r_desc": None,
        "energy_kcal": None if kcal is None else round(kcal),
        "gl": photo_meals.total([photo_meals.dish_gl(i) for i in items]),
        "recipe_code": None,
        "match_status": meal["match_status"],
        "confirmed": meal["confirmed"],
        "items": meal["items"],
        "reviewed_items": None,
        "no_food": False,
    }
    if meal["match_status"] != "verified":
        return fields
    if photo_meals.is_no_food(meal):
        fields.update(food_name="No food", energy_kcal=0, gl=0, reviewed_items=[], no_food=True)
        return fields

    ids = [meal["recall_id"], *(meal.get("extra_row_ids") or [])]
    entries = meal.get("staff_items") or []
    reviewed = [
        {
            "item_id": (entries[n] if n < len(entries) else {}).get("item_id"),
            "name": rows[row_id].get("Food_Name"),
            "quantity": rows[row_id].get("Food_Qty"),
            "unit": rows[row_id].get("R_desc"),
            "energy_kcal": rows[row_id].get("Energy_Kcal"),
            "gl": rows[row_id].get("GL"),
        }
        for n, row_id in enumerate(ids) if row_id in rows
    ]
    energy = photo_meals.total([d["energy_kcal"] for d in reviewed])
    fields.update(
        food_name=", ".join(d["name"] or "Food" for d in reviewed) or "Pending",
        energy_kcal=None if energy is None else round(energy),
        gl=photo_meals.total([d["gl"] for d in reviewed]),
        reviewed_items=reviewed,
    )
    return fields


@router.get("/recall", tags=["recall"])
def get_recall_history_v2(
    date: Optional[str] = Query(None),
    meal_slot: Optional[MealSlot] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user_id: str = Depends(get_current_user),
):
    """v1 history plus recipe_code, photo URLs and review_status. A photo meal is
    one entry with match_status and items, however many dishes it has."""
    sb = get_supabase()

    def _query():
        q = sb.table("DietRecall").select("*").eq("user_id", user_id)
        if date:
            q = q.eq("Date", date)
        if meal_slot:
            q = q.eq("meal_slot", meal_slot.value)
        return q.order("Date", desc=True)

    meals = {
        m["recall_id"]: m
        for m in fetch_all_rows(lambda: (
            sb.table("PhotoMeal").select("*").eq("user_id", user_id).eq("state", "active").order("recall_id")
        ))
    }
    other_dishes = {row_id for m in meals.values() for row_id in m.get("extra_row_ids") or []}
    every_row = fetch_all_rows(_query)
    by_id = {r.get("ID"): r for r in every_row}
    rows = recall_v1._sort_recall_rows([r for r in every_row if r.get("ID") not in other_dishes])
    page = rows[offset: offset + limit]

    ids = [r["ID"] for r in page if r.get("ID")]
    reviews = {}
    if ids:
        data = (
            sb.table("MealImageReview").select("diet_recall_id, review_status")
            .in_("diet_recall_id", ids).execute().data or []
        )
        reviews = {r["diet_recall_id"]: r["review_status"] for r in data}

    items = []
    for row in page:
        entry = {
            "id": row.get("ID"),
            "date": row.get("Date"),
            "meal_slot": row.get("meal_slot"),
            "food_name": row.get("Food_Name"),
            "food_qty": row.get("Food_Qty"),
            "r_desc": row.get("R_desc"),
            "energy_kcal": row.get("Energy_Kcal"),
            "gl": row.get("GL"),
            "notes": row.get("notes"),
            "recipe_code": row.get("Food_Name_desc"),
            "image_url_pre": row.get("image_url_pre"),
            "image_url_post": row.get("image_url_post"),
            "review_status": reviews.get(row.get("ID")),
            "match_status": None,
            "confirmed": None,
            "items": None,
            "reviewed_items": None,
        }
        meal = meals.get(row.get("ID"))
        if meal:
            entry.update(_photo_meal_fields(meal, by_id))
        items.append(entry)
    return {"items": items, "total": len(rows)}


# ─── Plan generation, for developers ──────────────────────────────────────────

@router.get("/plan/log", tags=["developer"])
def get_plan_log(
    user_id: str = Query(...),
    _caller: str = Depends(get_current_user),
    _role: str = Depends(require_admin),
):
    """Where one participant's latest plan run is, and what it printed."""
    session = (
        get_supabase().table("BE_Onboarding_Sessions").select("plan_status")
        .eq("user_id", user_id).order("created_at", desc=True).limit(1).execute().data
    )
    try:
        lines, started_at = plan_log.read(user_id), plan_log.started_at(user_id)
        job, available = plan_log.job_state(user_id), True
    except Exception:  # Redis is down: the status is still worth showing
        lines, started_at, job, available = [], None, None, False
    return {
        "user_id": user_id,
        "plan_status": session[0].get("plan_status") if session else None,
        "job": job,
        "started_at": started_at,
        "lines": lines,
        "log_available": available,
        "now": time.time(),
    }


# ─── Outside food ─────────────────────────────────────────────────────────────

@router.get("/outside-foods/cuisine-types", tags=["outside-foods"])
def get_cuisine_types_v2(_user_id: str = Depends(get_current_user)):
    sb = get_supabase()
    rows = fetch_all_rows(lambda: sb.table("cuisine_dishes").select("cuisine_type, recipe_code"))
    counts: dict = {}
    for r in rows:
        name = str(r.get("cuisine_type") or "").strip()
        if name:
            counts[name] = counts.get(name, 0) + 1
    return [{"name": name, "dish_count": counts[name]} for name in sorted(counts)]


# ─── Meta ─────────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _commit() -> Optional[str]:
    if os.environ.get("GIT_COMMIT"):
        return os.environ["GIT_COMMIT"]
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=os.path.dirname(__file__),
            capture_output=True, text=True, timeout=5, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


@router.get("/meta", tags=["meta"])
def get_meta():
    """Which server is this? Open on purpose: it is checked before sign-in."""
    return {
        "environment": os.environ.get("ADAM_ENVIRONMENT") or "production",
        "commit": _commit(),
        "reading_engine": f"{photo_meals.ENGINE}:{reading_model()}",
    }


# ─── Missing menus (dashboard) ────────────────────────────────────────────────

@router.get("/users/menu-gaps", tags=["users"])
def menu_gaps(
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Onboarded, active participants with no menu for today or any later day.
    GET /users' has_plan_rows counts every week, so it cannot show a missed one.
    A new plan starts tomorrow, which counts as having a menu."""
    today = datetime.now(_IST).date().isoformat()
    sb = get_supabase()

    def participants():
        query = sb.table("UserRoles").select("user_id, is_active").eq("role", "participant")
        if role == "coordinator":
            query = query.ilike("participant_id", "A%")
        return query.order("user_id")

    left = {uid for uid, row in participant_statuses(sb).items() if row.get("status") != "active"}
    ids = [p["user_id"] for p in fetch_all_rows(participants)
           if p.get("is_active") is not False and p["user_id"] not in left]
    if not ids:
        return {"date": today, "user_ids": [], "no_gl_user_ids": []}
    onboarded = {
        row["user_id"] for row in fetch_all_rows(
            lambda: sb.table("BE_Onboarding_Sessions").select("user_id").in_("user_id", ids).order("user_id")
        )
    }
    upcoming = fetch_all_rows(
        lambda: sb.table("Recommendation").select("user_id, plan_id").in_("user_id", ids)
        .gte("Date", today).eq("is_outside_food", False).order("Pkey")
    )
    with_menu = {row["user_id"] for row in upcoming}
    # GL is worked out when a plan is written; some plans end up without it.
    plan_ids = sorted({row["plan_id"] for row in upcoming if row.get("plan_id")})
    with_gl = set()
    if plan_ids:
        with_gl = {
            row["plan_id"] for row in fetch_all_rows(
                lambda: sb.table("FinalSummary").select("plan_id, GL").in_("plan_id", plan_ids)
                .gte("Date", today).order("Pkey")
            )
            if row.get("GL") is not None
        }
    no_gl = {row["user_id"] for row in upcoming if row.get("plan_id") and row["plan_id"] not in with_gl}
    return {"date": today, "user_ids": sorted(onboarded - with_menu), "no_gl_user_ids": sorted(no_gl)}
