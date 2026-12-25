"""A meal photographed in the app and read on the participant's phone (/api/v2).

Three versions of the meal are kept and never overwrite each other:
    MealImageReading                      what the model said (insert only)
    PhotoMeal.items                       what the participant said
    PhotoMeal.matches / .staff_items      what matching and study staff decided

The meal's DietRecall rows hold the participant's dishes and the phone's numbers
until study staff confirm or change the match, and the staff's version after
that. So every screen and plot that already reads DietRecall keeps working, and
the participant sees what they saw at capture until a person has checked it.
match_status is "none", "matched" (suggested only) or "verified".
"""

import json
import logging
import math
import threading
import uuid
from datetime import date as date_type, datetime, timezone
from typing import Optional

from postgrest.exceptions import APIError

from core.supabase import fetch_all_rows, get_supabase
from see_reading.parser import parse_item
from see_reading.prices import cost_usd
from services import meal_matching
from services.recall import build_diet_recall_food_rows

logger = logging.getLogger("backend.services.photo_meals")

ENGINE = "phone"

# One writer at a time: a meal's rows are rewritten in several steps, and the
# matching task can finish while the participant is still editing.
_LOCK = threading.RLock()

_MISSING_TABLE = {"PGRST205", "42P01"}
_DUPLICATE = "23505"

_EMPTY_ROW = {"Food_Name_desc": None, "R_desc": None, "Food_Qty": None, "Energy_Kcal": None, "GL": None}
_PENDING_ROW = {**_EMPTY_ROW, "Food_Name": "Pending", "notes": "pending_review", "verified_by_coordinator": False}
_NO_FOOD_ROW = {**_EMPTY_ROW, "Food_Name": "No food", "Energy_Kcal": 0, "GL": 0}
_BASE_COLUMNS = "user_id, Date, Time, plan_id, meal_slot, image_url_pre, image_url_post, created_at"


class MealClosed(Exception):
    """The meal was rejected or deleted."""


class NotYours(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _one(query) -> Optional[dict]:
    data = query.limit(1).execute().data
    return data[0] if data else None


def find(recall_id: Optional[str], sb=None) -> Optional[dict]:
    """The photo meal with this DietRecall ID, or None. Also None on a database
    without the table, so the v1 paths that call this keep working there."""
    if not recall_id:
        return None
    try:
        return _one((sb or get_supabase()).table("PhotoMeal").select("*").eq("recall_id", recall_id))
    except APIError as exc:
        if exc.code in _MISSING_TABLE:
            return None
        raise


def row_ids(user_id: str, sb=None) -> set[str]:
    """The DietRecall IDs that make up this participant's photo meals."""
    sb = sb or get_supabase()
    try:
        meals = fetch_all_rows(lambda: (
            sb.table("PhotoMeal").select("recall_id, extra_row_ids")
            .eq("user_id", user_id).eq("state", "active").order("recall_id")
        ))
    except APIError as exc:
        if exc.code in _MISSING_TABLE:
            return set()
        raise
    return {i for m in meals for i in [m["recall_id"], *(m.get("extra_row_ids") or [])]}


def find_by_review(review_id: str) -> Optional[dict]:
    return _one(get_supabase().table("PhotoMeal").select("*").eq("review_id", review_id))


def active_items(meal: dict) -> list[dict]:
    return [i for i in meal.get("items") or [] if not i.get("removed")]


# ─── Numbers ──────────────────────────────────────────────────────────────────

def _positive(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def dish_kcal(item: dict) -> Optional[float]:
    per_100g = (item.get("nutrients_per_100g") or {}).get("kcal")
    grams = item.get("grams")
    if per_100g is None or grams is None:
        return None
    return per_100g * grams / 100


def dish_gl(item: dict, gi: Optional[float] = None) -> Optional[float]:
    """GI x carbohydrate / 100, the study's formula. Unknown stays None."""
    carbs = (item.get("nutrients_per_100g") or {}).get("carbs_g")
    grams = item.get("grams")
    gi = item.get("gi") if gi is None else gi
    if gi is None or carbs is None or grams is None:
        return None
    return gi * carbs * grams / 10000


def total(values: list) -> Optional[float]:
    if not values or any(v is None for v in values):
        return None
    return round(sum(values), 2)


def recipe_facts(sb, codes) -> dict:
    """Recipe_Code -> name, study GI, carbohydrate and portion."""
    codes = sorted({c for c in codes if c})
    if not codes:
        return {}
    recipes = (
        sb.table("Recipe").select("Recipe_Code, Recipe_Name, Recipe_Category, Carbohydrate_g")
        .in_("Recipe_Code", codes).execute().data or []
    )
    tags = {
        t["Recipe_Code"]: t
        for t in sb.table("RecipeTagging").select("*").in_("Recipe_Code", codes).execute().data or []
    }
    categories = sorted({r["Recipe_Category"] for r in recipes if r.get("Recipe_Category")})
    gi = {}
    if categories:
        rows = sb.table("SubCategory_foods_GI_GL").select("Code, GI_Avg").in_("Code", categories).execute().data
        gi = {r["Code"]: _positive(r.get("GI_Avg")) for r in rows or []}
    facts = {}
    for r in recipes:
        tag = tags.get(r["Recipe_Code"], {})
        facts[r["Recipe_Code"]] = {
            "name": r.get("Recipe_Name"),
            "category": r.get("Recipe_Category"),
            "gi": gi.get(r.get("Recipe_Category")),
            "carbs_g": _positive(r.get("Carbohydrate_g")),
            "unit": tag.get("Description"),
            "description": tag.get("Portion description"),
            "portion": _positive(tag.get("Portion")),
            "portion_weight_g": _positive(tag.get("Portion weight (g)")),
        }
    return facts


# ─── DietRecall rows ──────────────────────────────────────────────────────────

def _phone_row(item: dict, gi: Optional[float] = None) -> dict:
    """A row from the phone's own numbers. It has no recipe code, so it adds to
    energy and GL but not to the per-nutrient totals."""
    kcal = dish_kcal(item)
    gl = dish_gl(item, gi)
    return {
        **_EMPTY_ROW,
        "Food_Name": item.get("name") or "Food",
        "R_desc": item.get("unit"),
        "Food_Qty": item.get("quantity"),
        "Energy_Kcal": None if kcal is None else int(round(kcal)),
        "GL": None if gl is None else round(gl, 2),
    }


def _recipe_row(item: dict, code: str, quantity, unit, gi, facts: dict) -> dict:
    """A row for a matched recipe. quantity is in the recipe's own unit, in
    servings ("srv") or in grams ("g")."""
    fact = facts.get(code) or {}
    weight = fact.get("portion_weight_g")
    if quantity is None:
        quantity, unit = item.get("grams"), "g"
    unit = str(unit or "").strip().lower()

    built = []
    # Without a portion weight, grams would be read as a count of the recipe's
    # unit (150 g as 150 katori), so the phone's numbers are kept instead.
    if fact and quantity is not None and not (unit == "g" and not weight):
        built = build_diet_recall_food_rows([{"recipe_code": code, "quantity": quantity, "unit": unit}])
    if not built:
        return _phone_row(item, gi if gi is not None else fact.get("gi"))

    row = {**_EMPTY_ROW, **built[0]}
    if gi is not None and fact.get("carbs_g") is not None:
        if unit == "g":
            portions = float(quantity) / weight
        elif unit == "srv":
            portions = float(quantity)
        else:
            portions = float(quantity) / (fact.get("portion") or 1.0)
        row["GL"] = round(gi * fact["carbs_g"] * portions / 100, 2)
    return row


def _base_row(sb, recall_id: str) -> Optional[dict]:
    return _one(sb.table("DietRecall").select(_BASE_COLUMNS).eq("ID", recall_id))


def _write_rows(sb, meal: dict, rows: list[dict], note: str, verified: bool = False) -> None:
    """One DietRecall row per dish. The first keeps the meal's ID."""
    recall_id = meal["recall_id"]
    base = _base_row(sb, recall_id)
    if not base:
        return
    if meal.get("extra_row_ids"):
        sb.table("DietRecall").delete().in_("ID", meal["extra_row_ids"]).execute()
    extra = [str(uuid.uuid4()) for _ in rows[1:]]
    # Recorded before inserting, so a failure half way leaves no unknown rows.
    sb.table("PhotoMeal").update({"extra_row_ids": extra}).eq("recall_id", recall_id).execute()
    meal["extra_row_ids"] = extra

    flags = {"notes": note, "verified_by_coordinator": verified}
    first = {**rows[0], **flags} if rows else _PENDING_ROW
    sb.table("DietRecall").update(first).eq("ID", recall_id).execute()
    for row_id, row in zip(extra, rows[1:]):
        sb.table("DietRecall").insert({**base, **row, **flags, "ID": row_id}).execute()


# ─── What the dashboard reads ─────────────────────────────────────────────────

def review_json(sb, meal: dict) -> str:
    """MealImageReview.tracked_foods_by_ai, in the shape the dashboard already
    reads. The dishes are the participant's; matches are filled in when known."""
    items = active_items(meal)
    matches = {m["item_id"]: m for m in meal.get("matches") or []}
    codes = [m.get("recipe_code") for m in matches.values()]
    codes += [c.get("recipe_code") for m in matches.values() for c in m.get("candidates") or []]
    facts = recipe_facts(sb, codes)

    def candidate(code: str) -> dict:
        fact = facts.get(code) or {}
        return {
            "recipe_code": code,
            "recipe_name": fact.get("name"),
            "recipe_category": fact.get("category"),
            "recipe_description": fact.get("unit"),
            "recipe_weight_g": fact.get("portion_weight_g"),
        }

    foods = []
    for item in items:
        match = matches.get(item["item_id"]) or {}
        code = match.get("recipe_code")
        matched = {**candidate(code), "portion": (facts.get(code) or {}).get("portion")} if code else None
        grams = item.get("grams")
        weight = (matched or {}).get("recipe_weight_g")
        quantity = None
        if grams is not None:
            quantity = {
                "food_id": item["item_id"],
                "quantity_g": grams,
                "quantity_g_min": grams,
                "quantity_g_max": grams,
                "serving_multiplier": grams / weight if weight else None,
                "quantity_confidence": None,
                "quantity_method": "participant",
            }
        foods.append({
            "food_id": item["item_id"],
            "name": item["name"],
            "description": item["name"],
            "source": item.get("source"),
            "grams": grams,
            "unit": item.get("unit"),
            "unit_quantity": item.get("quantity"),
            "gi": item.get("gi"),
            "nutrients_per_100g": item.get("nutrients_per_100g"),
            "match": {
                "food_id": item["item_id"],
                "status": "accepted" if code else ("unidentified" if match else "not matched yet"),
                "matched": matched,
                "match_confidence": match.get("confidence"),
                "reasoning": "",
                "candidates_considered": [candidate(c["recipe_code"]) for c in match.get("candidates") or []],
            },
            "quantity": quantity,
        })

    flags = []
    if meal.get("reading_status") == "failed":
        hint = "check the listed foods against it" if foods else "enter the foods by hand"
        flags.append(f"the photo could not be read: {hint}")
    elif not foods:
        flags.append("no food listed")
    return json.dumps({
        "engine": ENGINE,
        "analysis_id": meal["recall_id"],
        "match_status": meal.get("match_status"),
        "model": meal.get("model"),
        "prompt_version": meal.get("prompt_version"),
        "foods": foods,
        "flags": flags,
    })


def _update_review(sb, meal: dict, **fields) -> None:
    fields["tracked_foods_by_ai"] = review_json(sb, meal)
    sb.table("MealImageReview").update(fields).eq("id", meal["review_id"]).execute()


# ─── Creating ─────────────────────────────────────────────────────────────────

_READING_FIELDS = (
    "model", "prompt_version", "status", "error_kind", "latency_ms",
    "prompt_tokens", "cached_tokens", "completion_tokens", "items",
)


def _latest_reading(sb, column: str, value: str) -> Optional[dict]:
    rows = sb.table("MealImageReading").select("*").eq(column, value).execute().data
    return max(rows, key=lambda r: r["attempt"]) if rows else None


def _record_reading(sb, row: dict) -> tuple[Optional[dict], bool]:
    """Insert the reading unless the phone already sent exactly this one. Return
    (the earlier reading of this meal, or None; whether a row was added)."""
    seen = _latest_reading(sb, "client_reading_id", row["client_reading_id"])
    if seen:
        if seen["user_id"] != row["user_id"]:
            raise NotYours()
        if all(seen.get(k) == row.get(k) for k in _READING_FIELDS):
            return seen, False
        # "Try again": the same meal, read again.
        row.update(recall_id=seen["recall_id"], review_id=seen["review_id"], attempt=seen["attempt"] + 1)
    try:
        sb.table("MealImageReading").insert(row).execute()
    except APIError as exc:
        if exc.code != _DUPLICATE:
            raise
        # The same request arrived twice at once.
        seen = _latest_reading(sb, "client_reading_id", row["client_reading_id"])
        if seen["user_id"] != row["user_id"]:
            raise NotYours()
        return seen, False
    return seen, True


def _items_from_reading(reading: Optional[dict]) -> list[dict]:
    """The model's dishes, standing in until the participant's own list arrives."""
    items = []
    for index, raw in enumerate((reading or {}).get("items") or []):
        parsed = parse_item(raw)
        if parsed is None:
            continue
        items.append({
            "item_id": f"model-{index}",
            "source": "model",
            "model_index": index,
            "barcode": None,
            "name": parsed["name"],
            "unit": parsed["unit"],
            "quantity": parsed["quantity"],
            "grams": parsed["grams"],
            "nutrients_per_100g": {
                "kcal": parsed["kcal_100g"], "protein_g": parsed["protein_100g"],
                "carbs_g": parsed["carbs_100g"], "fat_g": parsed["fat_100g"],
            },
            "gi": parsed.get("gi"),
            "removed": False,
        })
    return items[:8]


def _apply_new_reading(sb, recall_id: str, reading: dict) -> None:
    with _LOCK:
        meal = find(recall_id)
        if not meal or meal["state"] != "active":
            return
        fields = {
            "model": reading.get("model"), "prompt_version": reading.get("prompt_version"),
            "reading_status": reading.get("status"), "updated_at": _now(),
        }
        # Until the participant sends a list of their own, the model's dishes stand in.
        stand_in = meal["revision"] == 0 and meal["match_status"] != "verified"
        if stand_in:
            fields.update(
                items=_items_from_reading(reading), match_status="none",
                matches=None, match_method=None, matched_at=None,
            )
        sb.table("PhotoMeal").update(fields).eq("recall_id", recall_id).execute()
        meal.update(fields)
        if stand_in:
            _write_rows(sb, meal, [_phone_row(i) for i in active_items(meal)], "reading")
        _update_review(sb, meal)


def create(
    user_id: str,
    plan_id: str,
    meal_slot: str,
    image_url_pre: str,
    note: Optional[str],
    day: Optional[str],
    reading: Optional[dict],
) -> tuple[str, str]:
    """Return (recall_id, review_id). Sending the same reading again returns the
    same pair and adds nothing; a later reading of the same meal replaces it."""
    sb = get_supabase()
    recall_id, review_id = str(uuid.uuid4()), str(uuid.uuid4())

    if reading:
        seen, added = _record_reading(sb, {
            **{k: reading.get(k) for k in ("client_reading_id", *_READING_FIELDS)},
            "attempt": 1,
            "recall_id": recall_id,
            "review_id": review_id,
            "user_id": user_id,
            "cost_usd": cost_usd(
                reading.get("model"), reading.get("prompt_tokens"),
                reading.get("cached_tokens"), reading.get("completion_tokens"),
            ),
        })
        if seen:
            recall_id, review_id = seen["recall_id"], seen["review_id"]
            if find(recall_id):
                if added:
                    _apply_new_reading(sb, recall_id, reading)
                return recall_id, review_id

    # Upserts: a re-send after a half-finished attempt completes it.
    now = datetime.now(timezone.utc)
    placeholder = {
        "ID": recall_id,
        "user_id": user_id,
        "Date": day or str(date_type.today()),
        "Time": now.strftime("%H:%M:%S"),
        "created_at": now.isoformat(),
        "plan_id": plan_id,
        "meal_slot": meal_slot,
        "image_url_pre": image_url_pre,
        "image_url_post": None,
    }
    sb.table("DietRecall").upsert({**placeholder, **_PENDING_ROW}).execute()
    sb.table("DietRecallBuffer").upsert({**placeholder, "status": "pending"}).execute()
    sb.table("MealImageReview").upsert({
        "id": review_id,
        "user_id": user_id,
        "diet_recall_id": recall_id,
        "pre_image_id": image_url_pre,
        "post_image_id": None,
        "review_status": "pending",
        "created_at": now.isoformat(),
        "participant_note": note,
    }).execute()

    meal = {
        "recall_id": recall_id,
        "review_id": review_id,
        "user_id": user_id,
        "state": "active",
        "model": (reading or {}).get("model"),
        "prompt_version": (reading or {}).get("prompt_version"),
        "reading_status": (reading or {}).get("status"),
        "items": _items_from_reading(reading),
        "confirmed": False,
        "revision": 0,
        "match_status": "none",
        "extra_row_ids": [],
    }
    with _LOCK:
        sb.table("PhotoMeal").upsert(meal).execute()
        _write_rows(sb, meal, [_phone_row(i) for i in active_items(meal)], "reading")
        _update_review(sb, meal)
    return recall_id, review_id


# ─── The participant's edits ──────────────────────────────────────────────────

def set_items(recall_id: str, items: list[dict], confirmed: bool, feedback: Optional[str]) -> dict:
    """Replace the participant's list. Changed dishes clear the ticks."""
    with _LOCK:
        sb = get_supabase()
        meal = find(recall_id)
        if not meal or meal["state"] != "active":
            raise MealClosed()
        changed = items != meal["items"]
        fields = {"confirmed": confirmed, "updated_at": _now()}
        if feedback is not None:
            fields["feedback"] = feedback
        if changed:
            fields.update(
                items=items, revision=meal["revision"] + 1, match_status="none",
                matches=None, match_method=None, matched_at=None,
                staff_items=None, verified_by=None, verified_at=None,
            )
        sb.table("PhotoMeal").update(fields).eq("recall_id", recall_id).execute()
        meal.update(fields)
        if changed:
            _write_rows(sb, meal, [_phone_row(i) for i in active_items(meal)], "reading")
            base = _base_row(sb, recall_id)
            if base:  # back in the waiting list if it had been approved
                sb.table("DietRecallBuffer").upsert({**base, "ID": recall_id, "status": "pending"}).execute()
            _update_review(
                sb, meal, review_status="pending", reviewed_by=None,
                reviewed_at=None, reviewed_foods_by_human=None,
            )
        return meal


# ─── Tick one: matching ───────────────────────────────────────────────────────

def _current(meal: Optional[dict], revision: int) -> bool:
    return bool(
        meal and meal["state"] == "active" and meal["revision"] == revision and meal["match_status"] != "verified"
    )


def _with_alternates(sb, recall_id: str, items: list[dict]) -> list[dict]:
    """Each dish still under the model's name also carries the model's other names."""
    reading = _latest_reading(sb, "recall_id", recall_id)
    read = (reading or {}).get("items") or []
    dishes = []
    for item in items:
        index = item.get("model_index")
        raw = read[index] if isinstance(index, int) and 0 <= index < len(read) else None
        dish = dict(item)
        if isinstance(raw, dict) and str(raw.get("name") or "").strip().lower() == item["name"].strip().lower():
            alternates = raw.get("alternates") if isinstance(raw.get("alternates"), list) else []
            dish["alternates"] = [a["name"] for a in alternates[:4] if isinstance(a, dict) and isinstance(a.get("name"), str)]
        dishes.append(dish)
    return dishes


def run_matching(recall_id: str, revision: int) -> None:
    """Runs after the response. Results for a list the participant has since
    changed are dropped."""
    try:
        meal = find(recall_id)
        if not _current(meal, revision) or not active_items(meal):
            return
        matches = meal_matching.match_dishes(_with_alternates(get_supabase(), recall_id, active_items(meal)))
        if matches is None:
            return
        with _LOCK:
            sb = get_supabase()
            meal = find(recall_id)
            if not _current(meal, revision):
                return
            # A suggestion for staff: the meal's rows, and so every figure, stay as they are.
            # The first tick is only for a dish actually matched, not for a list to pick from.
            matched = any(m.get("recipe_code") for m in matches)
            fields = {
                "matches": matches, "match_status": "matched" if matched else "none",
                "match_method": meal_matching.METHOD, "matched_at": _now(),
            }
            sb.table("PhotoMeal").update(fields).eq("recall_id", recall_id).execute()
            meal.update(fields)
            _update_review(sb, meal)
    except Exception:
        logger.exception("Matching failed for meal %s", recall_id)


# ─── Tick two: staff review ───────────────────────────────────────────────────

def _staff_entries(reviewed: Optional[str]) -> Optional[list[dict]]:
    """The dashboard's recipe pickers, or None if nothing usable was sent."""
    try:
        parsed = json.loads(reviewed) if reviewed else None
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, list):
        return None
    return [e for e in parsed if isinstance(e, dict)] or None


def verify(recall_id: str, reviewed: Optional[str], reviewer: str) -> None:
    """Write the staff-approved foods. `reviewed` is reviewed_foods_by_human:
    [{recipe_code, recipe_name, quantity, unit, item_id?, gi?}]. Without it the
    matches are accepted as they are. Raises ValueError if there is nothing to
    approve."""
    with _LOCK:
        sb = get_supabase()
        meal = find(recall_id)
        if not meal or meal["state"] != "active":
            raise MealClosed()
        items = active_items(meal)
        entries = _staff_entries(reviewed)
        if entries is None:
            matched = {
                m["item_id"]: m["recipe_code"] for m in meal.get("matches") or [] if m.get("recipe_code")
            }
            if not matched:
                raise ValueError("No recipe has been picked for this meal. Open it and pick recipes first.")
            entries = [
                {"item_id": i["item_id"], "recipe_code": matched.get(i["item_id"]), "recipe_name": i["name"],
                 "quantity": i.get("grams"), "unit": "g"}
                for i in items
            ]

        by_id = {i["item_id"]: i for i in items}
        by_name = {i["name"].strip().lower(): i for i in items}
        facts = recipe_facts(sb, [e.get("recipe_code") for e in entries])
        rows = []
        for entry in entries:
            name = str(entry.get("recipe_name") or "").strip()
            code = entry.get("recipe_code")
            item = by_id.get(entry.get("item_id")) or by_name.get(name.lower())
            quantity, unit, gi = entry.get("quantity"), entry.get("unit"), entry.get("gi")
            if code:
                rows.append(_recipe_row(item or {"name": name or code}, code, quantity, unit, gi, facts))
                continue
            dish = dict(item or {"name": name})
            dish["name"] = name or dish.get("name")
            if unit == "g" and quantity is not None:  # staff corrected the weight
                if dish.get("grams") and dish.get("quantity") is not None:
                    dish["quantity"] = round(dish["quantity"] * quantity / dish["grams"], 2)
                dish["grams"] = quantity
            rows.append(_phone_row(dish, gi))

        fields = {
            "staff_items": entries, "match_status": "verified",
            "verified_by": reviewer, "verified_at": _now(),
        }
        sb.table("PhotoMeal").update(fields).eq("recall_id", recall_id).execute()
        meal.update(fields)
        _write_rows(sb, meal, rows, "verified", verified=True)
        sb.table("DietRecallBuffer").delete().eq("ID", recall_id).execute()
        _update_review(sb, meal)


def is_no_food(meal: dict) -> bool:
    """Study staff found no food in the photo. Approving foods always lists at
    least one, so an empty list means exactly this."""
    return meal.get("match_status") == "verified" and meal.get("staff_items") == []


def mark_no_food(recall_id: str, reviewer: str) -> None:
    """The meal stays in the diet log and counts for nothing. The participant's
    own list stays on PhotoMeal."""
    with _LOCK:
        sb = get_supabase()
        meal = find(recall_id)
        if not meal or meal["state"] != "active":
            raise MealClosed()
        fields = {
            "staff_items": [], "match_status": "verified",
            "verified_by": reviewer, "verified_at": _now(),
        }
        sb.table("PhotoMeal").update(fields).eq("recall_id", recall_id).execute()
        meal.update(fields)
        _write_rows(sb, meal, [_NO_FOOD_ROW], "verified", verified=True)
        sb.table("DietRecallBuffer").delete().eq("ID", recall_id).execute()
        _update_review(sb, meal)


def discard(recall_id: str, state: str) -> None:
    """Deleted: every row of the meal goes. The reading is kept."""
    with _LOCK:
        sb = get_supabase()
        meal = find(recall_id)
        if not meal:
            return
        sb.table("DietRecall").delete().in_("ID", [recall_id, *(meal.get("extra_row_ids") or [])]).execute()
        sb.table("DietRecallBuffer").delete().eq("ID", recall_id).execute()
        sb.table("PhotoMeal").update(
            {"state": state, "extra_row_ids": [], "updated_at": _now()}
        ).eq("recall_id", recall_id).execute()


def detail(meal: dict) -> dict:
    """Everything about one meal, for the staff review screen."""
    sb = get_supabase()
    latest = _latest_reading(sb, "recall_id", meal["recall_id"])
    reading = latest and {
        k: latest.get(k)
        for k in ("attempt", "model", "prompt_version", "status", "error_kind", "latency_ms", "items", "created_at")
    }
    codes = [m.get("recipe_code") for m in meal.get("matches") or []]
    codes += [e.get("recipe_code") for e in meal.get("staff_items") or []]
    items = [
        {**i, "kcal": dish_kcal(i), "gl": dish_gl(i)} for i in meal.get("items") or []
    ]
    return {
        **{k: meal.get(k) for k in (
            "recall_id", "review_id", "state", "confirmed", "feedback", "match_status",
            "match_method", "matches", "staff_items", "verified_by", "verified_at",
        )},
        "no_food": is_no_food(meal),
        "items": items,
        "recipes": recipe_facts(sb, codes),
        "reading": reading,
    }
