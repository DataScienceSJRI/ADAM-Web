import logging
from dataclasses import dataclass, field
from typing import List, Optional

from core.supabase import fetch_all_rows, get_supabase
from models.schemas import (
    MealSlot, OnDemandReplacementResponse, RecipeWithQty, ReplacementsResponse, SLOT_TO_TIMINGS,
    SwapAlternative, SwapItem, SwapResponse,
)
from services.data_loader import _fetch_main_code, get_recipes_excluded_by_nonveg_types
from services.profile_builder import build_profile
from services.swap_rules import (
    MAX_DISHES, MESSAGES, Budget, Dish, allergy_message, already_in_meal_message,
    choose_portions, combination_text, diet_message, distance, over_budget_message, over_limits,
    smallest_portions, totals,
)

_RECIPE_COLUMNS = "Recipe_Code, Recipe_Name, Recipe_Category, Carbohydrate_g, TotalDietaryFibre_FIBTG_g, Energy_ENERC_KJ"
_MAX_ALTERNATIVES = 4
_SUGGESTION_FLOOR = 0.6   # don't suggest a meal with much less energy than the one it replaces

logger = logging.getLogger("backend.services.replacement")

_ENERGY_TARGET_KCAL: dict = {
    MealSlot.BREAKFAST: 400.0,
    MealSlot.LUNCH: 600.0,
    MealSlot.DINNER: 600.0,
    MealSlot.SNACK: 200.0,
}


def _fetch_adam_approved_codes(sb) -> set[str]:
    """Recipe codes flagged ADAM_Recipes == 1 in Rec_ADAM_yes_no — the same
    eligibility gate calculate_recipe_gl.py and the main plan-generation
    pipeline use. Candidates outside this set shouldn't surface as swap
    suggestions even if they're otherwise a good GL match."""
    rows = sb.table("Rec_ADAM_yes_no").select("Recipe_Code, ADAM_Recipes").execute().data or []
    return {
        str(r["Recipe_Code"]).strip().upper()
        for r in rows
        if r.get("Recipe_Code") and str(r.get("ADAM_Recipes")) == "1"
    }


_DIET_COLUMN_MAP = {
    "veg": "Vegetarian",
    "vegan": "Vegetarian",
    "non-veg": "Non vegetarian",
    "egg": "Ovo-vegetarian",
    "ovo-veg": "Ovo-vegetarian",
}


def _fetch_diet_allowed_codes(sb, diet_type: Optional[str]) -> Optional[set[str]]:
    """
    Recipe codes allowed under the user's dietary_type preference — same
    columns/logic as services/data_loader.py's live filter (what the main
    plan-generation pipeline uses), reading RecipeTagging's 1/0
    "Vegetarian"/"Ovo-vegetarian" columns. "non-veg" and unknown/missing
    diet_type both mean no filtering (matches the main pipeline exactly),
    signalled by returning None rather than an empty/permissive set.
    """
    col = _DIET_COLUMN_MAP.get((diet_type or "").strip().lower())
    if col is None or col == "Non vegetarian":
        return None

    # RecipeTagging has ~5000 rows -- Supabase/PostgREST silently caps a plain
    # .execute() at 1000, which was dropping ~80% of recipes from this set and
    # wrongly treating genuinely-vegetarian/ovo-vegetarian dishes outside that
    # slice as not allowed (symptom: only a couple of outside-food dishes ever
    # showing up per cuisine). fetch_all_rows pages past that cap.
    rows = fetch_all_rows(lambda: (
        sb.table("RecipeTagging").select("Recipe_Code, Vegetarian, \"Ovo-vegetarian\"")
    ))

    def _as_float(v):
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    allowed: set[str] = set()
    for r in rows:
        code = r.get("Recipe_Code")
        if not code:
            continue
        veg = _as_float(r.get("Vegetarian"))
        if col == "Ovo-vegetarian":
            ovo = _as_float(r.get("Ovo-vegetarian"))
            ok = (veg == 1) or (veg == 0 and ovo == 1)
        else:
            ok = veg == 1
        if ok:
            allowed.add(str(code).strip().upper())
    return allowed


def _fetch_excluded_recipe_codes(sb, user_id: str) -> set[str]:
    """
    Union of recipes that should never be shown to this user — same
    sources/logic as services/data_loader.py's live filters:

    - Explicitly disliked: Recipes_LU (UID + Interaction=="U") and
      Recommendation rows where Reaction or Combo_Reaction == "dislike"
      (Food_Name_desc is the recipe code column there).
    - Allergens: BE_Preference_onboarding_details.health_details
      .allergy_food_codes (ingredient codes), mapped to recipes via
      Recipes_ingredient.Ing_Id -> Recipe_Code.
    """
    excluded: set[str] = set()

    lu_rows = (
        sb.table("Recipes_LU").select("Recipe_Code").eq("UID", user_id).eq("Interaction", "U").execute().data
    ) or []
    excluded.update(str(r["Recipe_Code"]).strip().upper() for r in lu_rows if r.get("Recipe_Code"))

    reaction_rows = (
        sb.table("Recommendation")
        .select("Food_Name_desc")
        .eq("user_id", user_id)
        .eq("Reaction", "dislike")
        .execute()
        .data
    ) or []
    excluded.update(str(r["Food_Name_desc"]).strip().upper() for r in reaction_rows if r.get("Food_Name_desc"))

    combo_rows = (
        sb.table("Recommendation")
        .select("Food_Name_desc")
        .eq("user_id", user_id)
        .eq("Combo_Reaction", "dislike")
        .execute()
        .data
    ) or []
    excluded.update(str(r["Food_Name_desc"]).strip().upper() for r in combo_rows if r.get("Food_Name_desc"))

    excluded.update(_fetch_allergen_codes(sb, user_id))
    return excluded


def _fetch_allergen_codes(sb, user_id: str) -> set[str]:
    health_rows = (
        sb.table("BE_Preference_onboarding_details").select("health_details").eq("user_id", user_id).execute().data
    ) or []
    allergy_codes: set[str] = set()
    for row in health_rows:
        details = row.get("health_details")
        if isinstance(details, dict):
            allergy_codes.update(str(c).strip() for c in (details.get("allergy_food_codes") or []) if c is not None)

    if not allergy_codes:
        return set()
    ing_rows = fetch_all_rows(lambda: (
        sb.table("Recipes_ingredient")
        .select("Recipe_Code, Ing_Id")
        .in_("Ing_Id", list(allergy_codes))
        .order("Recipe_Code")
    ))
    return {str(r["Recipe_Code"]).strip().upper() for r in ing_rows if r.get("Recipe_Code")}


def _fetch_preferred_subcategory_codes(sb, user_id: str) -> Optional[set[str]]:
    """
    Recipe codes whose Recipe_Category is one of the user's onboarding-
    preferred subcategories — BE_Preference_onboarding.sub_category stores
    Recipe_Category codes directly (e.g. "A1A"), Reaction != "disliked" (the
    same table/filter services/data_loader.py uses to constrain the LP model
    itself). Returns None (no restriction) if the user has no preference rows
    on file at all, so users who never went through that onboarding step
    aren't left with zero eligible candidates.
    """
    rows = (
        sb.table("BE_Preference_onboarding")
        .select("sub_category, Reaction")
        .eq("user_id", user_id)
        .execute()
        .data
    ) or []
    preferred_subcats = {
        str(r["sub_category"]).strip()
        for r in rows
        if r.get("sub_category") and str(r.get("Reaction") or "").strip().lower() != "disliked"
    }
    if not preferred_subcats:
        return None

    recipe_rows = fetch_all_rows(lambda: (
        sb.table("Recipe")
        .select("Recipe_Code, Recipe_Category")
        .in_("Recipe_Category", list(preferred_subcats))
        .order("Recipe_Code")
    ))
    return {str(r["Recipe_Code"]).strip().upper() for r in recipe_rows if r.get("Recipe_Code")}


def _fetch_outside_food_flags(
    sb, user_id: str, date: str, meal_slot: MealSlot, recipe_codes: list[str]
) -> set[str]:
    """
    Recipe codes among the given recipe_codes that are actually stamped
    is_outside_food=true in Recommendation for this (user_id, date, meal_slot).
    """
    if not recipe_codes:
        return set()
    timings = SLOT_TO_TIMINGS[meal_slot]
    rows = (
        sb.table("Recommendation")
        .select("Food_Name_desc, is_outside_food")
        .eq("user_id", user_id)
        .eq("Date", date)
        .eq("Timings", timings)
        .eq("is_outside_food", True)
        .in_("Food_Name_desc", recipe_codes)
        .execute()
        .data
    ) or []
    return {str(r["Food_Name_desc"]) for r in rows if r.get("Food_Name_desc")}


def _fetch_eligible_codes(sb, user_id: str, extra_categories: tuple[str, ...] = ()) -> set[str]:
    """
    Combines all eligibility gates candidates must pass to surface as a swap
    suggestion: ADAM-approved, matches the user's dietary preference, from a
    subcategory the user preferred at onboarding, and isn't disliked or an
    allergen — the same pool the main plan-generation pipeline draws from
    (services/data_loader.py), minus the meal-slot tag filter (deliberately
    not applied here — see _rank_alternatives_for_recipe).
    """
    eligible = _fetch_adam_approved_codes(sb)

    profile = build_profile(user_id)
    diet_type = (profile.get("diet_type") if profile else None) or ""
    diet_allowed = _fetch_diet_allowed_codes(sb, diet_type)
    if diet_allowed is not None:
        eligible &= diet_allowed
    elif diet_type.strip().lower() == "non-veg":
        # No Vegetarian/Ovo-vegetarian restriction for non-veg eaters, but narrow
        # further to the specific meat types selected at onboarding (non_veg_types),
        # if any — mirrors services/data_loader.py's plan-generation filter.
        eligible -= get_recipes_excluded_by_nonveg_types(profile.get("non_veg_types") if profile else None)

    preferred_codes = _fetch_preferred_subcategory_codes(sb, user_id)
    if preferred_codes is not None:
        if extra_categories:
            rows = fetch_all_rows(lambda: (
                sb.table("Recipe").select("Recipe_Code, Recipe_Category")
                .in_("Recipe_Category", list(extra_categories)).order("Recipe_Code")
            ))
            preferred_codes |= {str(r["Recipe_Code"]).strip().upper() for r in rows}
        eligible &= preferred_codes

    eligible -= _fetch_excluded_recipe_codes(sb, user_id)
    return eligible


def _compute_gl_map(sb, recipe_rows: list[dict]) -> dict[str, float]:
    """
    Compute GL for a list of recipe rows.
    GL = GI * Carbohydrate_g / 100
    GI is fetched from SubCategory_foods_GI_GL keyed by Recipe_Category (stored as Code).
    Returns {Recipe_Code: GL}.
    """
    if not recipe_rows:
        return {}

    categories = list({str(row.get("Recipe_Category") or "").strip() for row in recipe_rows if row.get("Recipe_Category")})
    gi_map: dict[str, float] = {}
    if categories:
        gi_resp = (
            sb.table("SubCategory_foods_GI_GL")
            .select("Code, GI_Avg")
            .in_("Code", categories)
            .execute()
        )
        gi_map = {
            str(r["Code"]).strip(): float(r.get("GI_Avg") or 0)
            for r in (gi_resp.data or [])
        }

    result: dict[str, float] = {}
    for row in recipe_rows:
        gi = gi_map.get(str(row.get("Recipe_Category") or "").strip(), 0.0)
        carb = float(row.get("Carbohydrate_g") or 0)
        fiber = float(row.get("TotalDietaryFibre_FIBTG_g") or 0)
        # result[str(row["Recipe_Code"])] = gi * max(0.0, carb - fiber) / 100.0
        result[str(row["Recipe_Code"])] = gi * carb / 100.0

    return result


def _fetch_portion_map(sb, recipe_codes: list[str]) -> dict[str, float]:
    """RecipeTagging.Portion per recipe code — the reference amount Recipe's
    nutrient columns (Carbohydrate_g etc.) were computed for. Needed to turn an
    absolute Food_Qty (e.g. "4.2 cups") into a proportion (Food_Qty / Portion)
    before scaling a full-portion GL/energy value, same convention
    services/recall.py's gl_for_quantity uses."""
    if not recipe_codes:
        return {}
    rows = (
        sb.table("RecipeTagging")
        .select("Recipe_Code, Portion")
        .in_("Recipe_Code", recipe_codes)
        .execute()
        .data
    ) or []
    result = {}
    for r in rows:
        try:
            result[str(r["Recipe_Code"])] = float(r["Portion"])
        except (TypeError, ValueError, KeyError):
            continue
    return result


def _fetch_slot_gl(sb, user_id: str, date: str, meal_slot: MealSlot) -> tuple[float, list[dict]]:
    """
    Return (total_gl, slot_rows) for the user's current plan for the given slot.
    Filters to the most recent plan_id to avoid stale rows from old plan versions.
    slot_rows includes Food_Name_desc (recipe code), Food_Qty, Pkey and plan metadata.
    """
    timings = SLOT_TO_TIMINGS[meal_slot]

    # Resolve the active plan_id as the one that actually has rows for `date`.
    # BE_Onboarding_Sessions.plan_id is NOT a history: it's UPDATEd keyed on
    # onboarding_id, so each newly generated plan overwrites the previous
    # plan_id there. Once a next-week plan has been auto-generated (day 6,
    # 9pm IST), that column only points at the NEW plan even while `date`
    # still falls in the OLD (still-current) week, causing this to match
    # zero rows for a date that does have data. Recommendation itself is the
    # only place plan history survives, so resolve straight from it.
    date_resp = (
        sb.table("Recommendation")
        .select("plan_id, Pkey")
        .eq("user_id", user_id)
        .eq("Date", date)
        .execute()
    )
    date_rows = date_resp.data or []
    if date_rows:
        # Normally exactly one plan_id covers a given date. If more than one
        # does (e.g. a regenerated plan left stale rows behind), prefer the
        # one with the highest Pkey (most recently inserted).
        active_plan_id = max(date_rows, key=lambda r: r.get("Pkey") or 0)["plan_id"]
    else:
        plan_resp = (
            sb.table("BE_Onboarding_Sessions")
            .select("plan_id")
            .eq("user_id", user_id)
            .not_.is_("plan_id", "null")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        active_plan_id = plan_resp.data[0]["plan_id"] if plan_resp.data else None

    query = (
        sb.table("Recommendation")
        .select("Pkey, Food_Name_desc, Food_Qty, plan_id, WeekNo, onboarding_id, is_outside_food")
        .eq("user_id", user_id)
        .eq("Date", date)
        .eq("Timings", timings)
    )
    if active_plan_id:
        query = query.eq("plan_id", active_plan_id)

    slot_rows = query.execute().data or []

    if not slot_rows:
        return 0.0, slot_rows

    codes = [str(r["Food_Name_desc"]) for r in slot_rows if r.get("Food_Name_desc")]
    recipe_rows = (
        sb.table("Recipe")
        .select("Recipe_Code, Recipe_Category, Carbohydrate_g, TotalDietaryFibre_FIBTG_g")
        .in_("Recipe_Code", codes)
        .execute()
    ).data or []

    gl_map = _compute_gl_map(sb, recipe_rows)
    qty_map = {str(r["Food_Name_desc"]): float(r.get("Food_Qty") or 1.0) for r in slot_rows}
    portion_map = _fetch_portion_map(sb, codes)
    # Food_Qty is an absolute quantity in the recipe's own portion unit (e.g.
    # "4.2 cups") — divide by Portion to get the proportion of a full portion
    # gl_map's per-recipe value represents, matching services/recall.py's
    # gl_for_quantity. Falls back to treating Food_Qty as already-a-proportion
    # only when Portion is unknown (missing RecipeTagging row).
    def _proportion(rc: str) -> float:
        qty = qty_map.get(rc, 1.0)
        portion = portion_map.get(rc)
        return (qty / portion) if portion and portion > 0 else qty

    total_gl = sum(gl_map.get(rc, 0.0) * _proportion(rc) for rc in codes)
    return total_gl, slot_rows


def _text(value) -> Optional[str]:
    text = str(value).strip() if value is not None else ""
    return text if text.lower() not in ("", "nan", "none") else None


def _positive(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _in_chunks(build_query, values: list, size: int = 200) -> list[dict]:
    """Run an in_() query a slice at a time, so a long list does not overflow the URL."""
    rows: list[dict] = []
    for start in range(0, len(values), size):
        rows.extend(build_query(values[start:start + size]).execute().data or [])
    return rows


def _load_dishes(sb, codes: list[str], recipe_rows: list[dict] | None = None) -> dict[str, Dish]:
    """Recipe_Code -> Dish, with GL and energy of one full portion."""
    codes = list(dict.fromkeys(str(c) for c in codes if c))
    if recipe_rows is None:
        recipe_rows = _in_chunks(
            lambda chunk: sb.table("Recipe").select(_RECIPE_COLUMNS).in_("Recipe_Code", chunk), codes
        )
    if not recipe_rows:
        return {}
    tags = {
        str(t["Recipe_Code"]): t
        for t in _in_chunks(
            lambda chunk: sb.table("RecipeTagging")
            .select("Recipe_Code, Description, Portion, \"Portion weight (g)\"")
            .in_("Recipe_Code", chunk),
            codes,
        )
    }
    gl_map = _compute_gl_map(sb, recipe_rows)

    dishes: dict[str, Dish] = {}
    for row in recipe_rows:
        code = str(row["Recipe_Code"])
        tag = tags.get(code, {})
        kj = _positive(row.get("Energy_ENERC_KJ"))
        dishes[code] = Dish(
            code=code,
            name=str(row.get("Recipe_Name") or ""),
            category=str(row.get("Recipe_Category") or "").strip(),
            unit=_text(tag.get("Description")) or "serving",
            portion=_positive(tag.get("Portion")),
            gl=gl_map.get(code, 0.0),
            kcal=kj / 4.184 if kj else 100.0,
            weight_g=_positive(tag.get("Portion weight (g)")),
            has_energy=kj is not None,
        )
    return dishes


def _planned_budget(dish: Dish, quantity: float) -> Budget:
    """GL and energy of a planned dish. `quantity` is its absolute amount, as in Food_Qty."""
    proportion = quantity / dish.portion if dish.portion else quantity
    return Budget(dish.gl * proportion, dish.kcal * proportion)


def _resolve_original(sb, recipe_code: str, quantity: float) -> tuple[Optional[Dish], Optional[Budget]]:
    """The planned recipe and its budget at `quantity`, or (None, None) if it
    or its subcategory is not known."""
    rc = str(recipe_code).strip()
    dish = _load_dishes(sb, [rc]).get(rc)
    if dish is None or not dish.category:
        return None, None
    return dish, _planned_budget(dish, quantity)


def _item(dish: Dish, quantity: float) -> RecipeWithQty:
    """`quantity` is a proportion; the item carries the absolute amount."""
    return RecipeWithQty(
        recipe_code=dish.code,
        recipe_name=dish.name,
        quantity=dish.amount(quantity),
        unit=dish.unit,
        gl=round(dish.gl * quantity, 2),
    )


def _rank_candidates(sb, candidates: list[dict], budget: Budget) -> list[Dish]:
    """
    Up to 3 of the candidate Recipe rows that can be swapped in within `budget`,
    each judged at the quantity choose_portions would give it, lowest GL first.
    A candidate whose smallest quantity is already over is left out.
    """
    if not candidates:
        return []
    dishes = _load_dishes(sb, [row["Recipe_Code"] for row in candidates], candidates)
    scored = []
    for dish in dishes.values():
        quantities = choose_portions([dish], budget)
        if quantities:
            scored.append((dish.gl * quantities[0], distance([dish], quantities, budget), dish.code, dish))
    return [s[-1] for s in sorted(scored, key=lambda s: s[:3])[:3]]


def _rank_alternatives_for_recipe(
    sb, recipe_code: str, quantity: float, eligible_codes: set[str]
) -> tuple[Optional[Budget], Optional[str], list[Dish]]:
    """
    "Same_category" group: up to 3 alternatives sharing the same
    Recipe_Category as recipe_code, ranked via _rank_candidates.

    Matching is by Recipe_Category only — no meal-slot tag filter — since that
    tag is inconsistently populated in RecipeTagging (e.g. some egg dishes are
    tagged for no slot at all) and would otherwise hide valid same-subcategory
    swaps.

    Candidates are restricted to eligible_codes (ADAM-approved, matches the
    user's dietary preference, not disliked/allergenic — see
    _fetch_eligible_codes) so suggestions stay within the same pool the plan
    itself was built from.

    Returns (budget, subcat, alternatives) — budget/subcat are None if the
    recipe or its subcategory couldn't be resolved.
    """
    rc = str(recipe_code).strip()
    original, budget = _resolve_original(sb, rc, quantity)
    if original is None:
        return None, None, []
    subcat = original.category

    candidate_resp = (
        sb.table("Recipe")
        .select(_RECIPE_COLUMNS)
        .eq("Recipe_Category", subcat)
        .neq("Recipe_Code", rc)
        .in_("Recipe_Code", list(eligible_codes))
        .limit(50)
        .execute()
    )
    candidates = candidate_resp.data or []
    return budget, subcat, _rank_candidates(sb, candidates, budget)


def _split_codes(value) -> list[str]:
    return [c.strip() for c in str(value or "").split(",") if c.strip()]


def _find_column_role(mapping_rows: list[dict], subcat: str) -> Optional[str]:
    """Which column of Main1_Main2_Mapping Subcategory `subcat` naturally
    belongs to: an exact Main1_Code match takes priority (that's its own
    dedicated row), else whichever of Main2_Code/Main3_Code/Optional lists it
    under."""
    for row in mapping_rows:
        if str(row.get("Main1_Code") or "").strip() == subcat:
            return "Main1_Code"
    for col in ("Main2_Code", "Main3_Code", "Optional"):
        for row in mapping_rows:
            if subcat in _split_codes(row.get(col)):
                return col
    return None


def _fetch_companion_subcategories(
    sb, user_id: str, date: str, meal_slot: MealSlot, exclude_recipe_code: str
) -> set[str]:
    """Recipe_Category of every OTHER recipe already planned in this
    (user_id, date, meal_slot) — what's already on the plate alongside the
    recipe being replaced."""
    timings = SLOT_TO_TIMINGS[meal_slot]
    rows = (
        sb.table("Recommendation")
        .select("Food_Name_desc")
        .eq("user_id", user_id)
        .eq("Date", date)
        .eq("Timings", timings)
        .execute()
        .data
    ) or []
    codes = {
        str(r["Food_Name_desc"]) for r in rows
        if r.get("Food_Name_desc") and str(r["Food_Name_desc"]) != str(exclude_recipe_code)
    }
    if not codes:
        return set()
    recipe_rows = (
        sb.table("Recipe").select("Recipe_Code, Recipe_Category").in_("Recipe_Code", list(codes)).execute().data
    ) or []
    return {str(r["Recipe_Category"]).strip() for r in recipe_rows if r.get("Recipe_Category")}


def _optional_companions_for_target(sb, mapping_rows: list[dict], target_subcat: str) -> set[str]:
    """
    Subcategories that are merely OPTIONAL accompaniments to target_subcat
    itself, per every row target_subcat appears in (as Main1_Code, or inside
    Main2_Code/Main3_Code/Optional). E.g. Black Coffee is Optional for Dosa's
    own row — so even though Coffee is genuinely on the plate, it isn't a real
    signal of what this meal is themed around and shouldn't drive the search.
    """
    result: set[str] = set()
    for row in mapping_rows:
        m1 = str(row.get("Main1_Code") or "").strip()
        row_all = (
            {m1} | set(_split_codes(row.get("Main2_Code")))
            | set(_split_codes(row.get("Main3_Code"))) | set(_split_codes(row.get("Optional")))
        )
        if target_subcat in row_all:
            result.update(_split_codes(row.get("Optional")))
    result.discard(target_subcat)
    return result


def _new_mapping_subcategories(sb, target_subcat: str, companion_subcats: set[str]) -> set[str]:
    """
    Subcategories that pair with the SAME companions target_subcat's own meal
    already has, restricted to target_subcat's own column-role (e.g. Dosa is
    a Main1_Code-type dish, so only other Main1_Code values are suggested —
    not Main3/Optional accompaniment types like chutney or buttermilk).

    Companions that are merely OPTIONAL accompaniments to target_subcat itself
    (see _optional_companions_for_target) are dropped before matching — e.g.
    Black Coffee being on the plate alongside Dosa shouldn't pull in "pairs
    with coffee" categories like Sandwich, since Coffee isn't a real signal of
    what the Dosa meal is themed around.

    A row qualifies if ANY remaining companion subcategory appears in
    Main1_Code, Main2_Code, or Main3_Code (union across companions, not
    requiring all of them at once). Optional is excluded from row-matching —
    it's a loose "goes with almost anything" bucket, so a companion only found
    there isn't a real pairing signal either.
    """
    # fillna("") before to_dict: a cached DataFrame round-trip turns blank
    # Main2_Code/Main3_Code/Optional cells into NaN (not None) wherever the
    # column also has real values elsewhere -- and `NaN or ""` evaluates to
    # NaN (truthy), so str(row.get(col) or "") below would silently produce
    # the literal string "nan" instead of "" without this.
    mapping_rows = _fetch_main_code().fillna("").to_dict("records")
    role = _find_column_role(mapping_rows, target_subcat)
    if role is None or not companion_subcats:
        return set()

    optional_for_target = _optional_companions_for_target(sb, mapping_rows, target_subcat)
    effective_companions = companion_subcats - optional_for_target
    if not effective_companions:
        return set()

    result: set[str] = set()
    for row in mapping_rows:
        m1 = str(row.get("Main1_Code") or "").strip()
        cols = {
            "Main1_Code": [m1] if m1 else [],
            "Main2_Code": _split_codes(row.get("Main2_Code")),
            "Main3_Code": _split_codes(row.get("Main3_Code")),
            "Optional": _split_codes(row.get("Optional")),
        }
        row_match_codes = set(cols["Main1_Code"]) | set(cols["Main2_Code"]) | set(cols["Main3_Code"])
        if row_match_codes & effective_companions:
            result.update(cols[role])

    result.discard(target_subcat)
    return result


def _rank_new_mapping_for_recipe(
    sb, recipe_code: str, budget: Budget, target_subcat: str, user_id: str, date: str, meal_slot: MealSlot,
    eligible_codes: set[str],
) -> list[Dish]:
    """
    "New_mapping" group: up to 3 alternatives from subcategories that pair
    with whatever else is already planned in this meal (via
    Main1_Main2_Mapping Subcategory), ranked the same way as Same_category.

    Candidates are restricted to eligible_codes (ADAM-approved, matches the
    user's dietary preference, not disliked/allergenic — see
    _fetch_eligible_codes) so suggestions stay within the same pool the plan
    itself was built from.
    """
    rc = str(recipe_code).strip()
    companion_subcats = _fetch_companion_subcategories(sb, user_id, date, meal_slot, rc)
    if not companion_subcats:
        return []

    candidate_subcats = _new_mapping_subcategories(sb, target_subcat, companion_subcats)
    if not candidate_subcats:
        return []

    candidate_resp = (
        sb.table("Recipe")
        .select(_RECIPE_COLUMNS)
        .in_("Recipe_Category", list(candidate_subcats))
        .neq("Recipe_Code", rc)
        .in_("Recipe_Code", list(eligible_codes))
        .limit(50)
        .execute()
    )
    candidates = candidate_resp.data or []
    return _rank_candidates(sb, candidates, budget)


def _fetch_current_quantities(
    sb, user_id: str, date: str, meal_slot: MealSlot, recipe_codes: list[str]
) -> dict[str, float]:
    """Look up each recipe's actual currently-planned Food_Qty from
    Recommendation for this user/date/slot — the real "original quantity" a
    replacement should be ranked against, rather than a guessed default."""
    if not recipe_codes:
        return {}
    timings = SLOT_TO_TIMINGS[meal_slot]
    rows = (
        sb.table("Recommendation")
        .select("Food_Name_desc, Food_Qty")
        .eq("user_id", user_id)
        .eq("Date", date)
        .eq("Timings", timings)
        .in_("Food_Name_desc", recipe_codes)
        .execute()
        .data
    ) or []
    result: dict[str, float] = {}
    for r in rows:
        code = r.get("Food_Name_desc")
        qty = r.get("Food_Qty")
        if not code or qty is None:
            continue
        try:
            result[str(code)] = float(qty)
        except (TypeError, ValueError):
            continue
    return result


def get_preapproved_replacements(
    date: str,
    day: int,
    meal_slot: MealSlot,
    recipe_codes: List[str],
    user_id: str,
    recipe_quantities: List[float] | None = None,
) -> ReplacementsResponse:
    """
    For each recipe in the combination, finds two groups of alternatives:

    - same_category: up to 3 alternatives sharing the recipe's own
      Recipe_Category (_rank_alternatives_for_recipe).
    - new_mapping: up to 3 alternatives from subcategories that pair with
      whatever else is already planned in this meal, via
      Main1_Main2_Mapping Subcategory (_rank_new_mapping_for_recipe) — e.g.
      replacing Dosa when Sambar is also planned surfaces Idli, since both
      pair with Sambar.

    Both groups are transposed into up to 3 alternate combinations each (one
    pick per position) — same shape/logic as before, just run twice against
    different candidate pools.

    recipe_codes may contain a single recipe (a single-dish swap) or several
    (a whole-slot combination) — the ranking and quantity logic is identical
    either way, applied independently per recipe.

    recipe_quantities are each recipe's current ABSOLUTE quantity (same
    convention as Food_Qty, e.g. "10" for 10 almonds). Any recipe missing an
    explicit value here (including when recipe_quantities is omitted
    entirely, e.g. the Flutter app currently never sends it) has its actual
    planned quantity looked up from Recommendation instead of guessing —
    only falls back to 1.0 if that lookup also finds nothing (e.g. the
    recipe isn't actually in the plan for this date/slot).
    """
    sb = get_supabase()

    quantities: list[Optional[float]] = list(recipe_quantities or [])
    while len(quantities) < len(recipe_codes):
        quantities.append(None)

    missing_codes = [rc for rc, q in zip(recipe_codes, quantities) if q is None]
    # Skip the Recommendation lookup entirely when every recipe already has an
    # explicit quantity — no need to touch the DB for something we already have.
    plan_qty_map = _fetch_current_quantities(sb, user_id, date, meal_slot, missing_codes) if missing_codes else {}

    resolved_quantities: list[float] = []
    for rc, q in zip(recipe_codes, quantities):
        if q is not None:
            resolved_quantities.append(q)
        elif rc in plan_qty_map:
            resolved_quantities.append(plan_qty_map[rc])
        else:
            logger.warning(
                "get_preapproved_replacements: no planned quantity found for %s on %s/%s — defaulting to 1.0",
                rc, date, meal_slot,
            )
            resolved_quantities.append(1.0)

    _, slot_rows = _fetch_slot_gl(sb, user_id, date, meal_slot)
    in_meal = {str(r.get("Food_Name_desc") or "").strip().upper() for r in slot_rows}
    eligible_codes = _fetch_eligible_codes(sb, user_id) - in_meal
    outside_food_codes = _fetch_outside_food_flags(sb, user_id, date, meal_slot, recipe_codes)

    per_recipe_same_category: list[tuple[list[Dish], Budget]] = []
    per_recipe_new_mapping: list[tuple[list[Dish], Budget]] = []
    total_original_gl = 0.0
    any_valid = False

    for rc, qty in zip(recipe_codes, resolved_quantities):
        if rc in outside_food_codes:
            # Already an outside-food dish -- zero alternatives, no swap offered.
            original, budget = _resolve_original(sb, rc, qty)
            if original is None:
                continue
            any_valid = True
            total_original_gl += budget.gl
            continue

        budget, subcat, same_cat_alts = _rank_alternatives_for_recipe(sb, rc, qty, eligible_codes)
        if budget is None:
            continue
        any_valid = True
        total_original_gl += budget.gl
        per_recipe_same_category.append((same_cat_alts, budget))

        new_mapping_alts = _rank_new_mapping_for_recipe(
            sb, rc, budget, subcat, user_id, date, meal_slot, eligible_codes
        )
        per_recipe_new_mapping.append((new_mapping_alts, budget))

    # A combination is judged as a whole, the way the swap request judges it:
    # against every dish it takes out, including one with no alternative of its
    # own, at the amount the plan has.
    replaced = [str(rc).strip() for rc in recipe_codes if rc not in outside_food_codes]
    amounts = [
        (str(r.get("Food_Name_desc") or ""), float(r.get("Food_Qty") or 1.0))
        for r in slot_rows if str(r.get("Food_Name_desc") or "") in replaced
    ]
    in_plan = {code for code, _ in amounts}
    amounts += [
        (code, qty) for code, qty in zip((str(rc).strip() for rc in recipe_codes), resolved_quantities)
        if code in replaced and code not in in_plan
    ]
    originals = _load_dishes(sb, replaced)
    whole = Budget()
    for code, qty in amounts:
        if code in originals:
            whole += _planned_budget(originals[code], qty)

    def _transpose(per_recipe: list[tuple[list[Dish], Budget]]) -> list[list[RecipeWithQty]]:
        result: list[list[RecipeWithQty]] = []
        for i in range(3):
            picks: dict[str, Dish] = {}
            for alts, _ in per_recipe:
                if i < len(alts):
                    picks.setdefault(alts[i].code, alts[i])
            dishes = list(picks.values())
            quantities = choose_portions(dishes, whole)
            if quantities:
                result.append([_item(d, q) for d, q in zip(dishes, quantities)])
        return result

    return ReplacementsResponse(
        date=date,
        day=day,
        meal_slot=meal_slot,
        original_gl=round(total_original_gl, 2) if any_valid else None,
        same_category=_transpose(per_recipe_same_category),
        new_mapping=_transpose(per_recipe_new_mapping),
    )


# ─── A swap the participant asks for ──────────────────────────────────────────

@dataclass
class _Swap:
    """A requested swap checked against the meal. `reason` says why it cannot be done."""
    reason: Optional[str] = None
    message: Optional[str] = None
    requested: list[Dish] = field(default_factory=list)
    quantities: list[float] = field(default_factory=list)   # proportions, one per requested dish
    replaced: list[Dish] = field(default_factory=list)      # planned dishes that would go
    replaced_set: set = field(default_factory=set)
    budget: Budget = field(default_factory=Budget)
    forbidden: set = field(default_factory=set)             # requested codes they must not eat
    kept: set = field(default_factory=set)                  # planned codes that stay
    slot_gl: float = 0.0
    slot_rows: list = field(default_factory=list)

    def refuse(self, reason: str, message: Optional[str] = None) -> "_Swap":
        self.reason, self.message = reason, message or MESSAGES[reason]
        return self


def _forbidden_codes(sb, user_id: str, codes: list[str]) -> tuple[set[str], set[str], str]:
    """Of `codes`: those against the participant's diet, those with an allergen,
    and the diet type."""
    profile = build_profile(user_id) or {}
    diet_type = (profile.get("diet_type") or "").strip().lower()
    against_diet: set[str] = set()
    allowed = _fetch_diet_allowed_codes(sb, diet_type)
    if allowed is not None:
        against_diet = {c for c in codes if c.upper() not in allowed}
    elif diet_type == "non-veg":
        excluded = get_recipes_excluded_by_nonveg_types(profile.get("non_veg_types"))
        against_diet = {c for c in codes if c.upper() in excluded}
    allergens = _fetch_allergen_codes(sb, user_id)
    return against_diet, {c for c in codes if c.upper() in allergens}, diet_type


def _check_swap(
    sb, user_id: str, date: str, meal_slot: MealSlot, recipe_codes: List[str],
    original_recipe_codes: List[str] | None,
) -> _Swap:
    swap = _Swap()
    codes = list(dict.fromkeys(str(c).strip() for c in recipe_codes))
    if len(codes) > MAX_DISHES:
        return swap.refuse("too_many_dishes")

    swap.slot_gl, swap.slot_rows = _fetch_slot_gl(sb, user_id, date, meal_slot)
    if not swap.slot_rows:
        return swap.refuse("no_meal")
    in_meal = {str(r.get("Food_Name_desc") or "") for r in swap.slot_rows} - {""}
    swap.replaced_set = set(original_recipe_codes) if original_recipe_codes else in_meal
    if not swap.replaced_set <= in_meal:
        return swap.refuse("original_not_found")
    # The row's own stamp: a code can be both a planned dish and an eating-out one.
    if any(
        r.get("is_outside_food") and str(r.get("Food_Name_desc") or "") in swap.replaced_set
        for r in swap.slot_rows
    ):
        return swap.refuse("outside_food")
    swap.kept = in_meal - swap.replaced_set

    dishes = _load_dishes(sb, codes + sorted(swap.replaced_set))
    swap.requested = [dishes[c] for c in codes if c in dishes]
    swap.replaced = [dishes[c] for c in sorted(swap.replaced_set) if c in dishes]
    for row in swap.slot_rows:
        code = str(row.get("Food_Name_desc") or "")
        if code in swap.replaced_set and code in dishes:
            swap.budget += _planned_budget(dishes[code], float(row.get("Food_Qty") or 1.0))

    against_diet, allergic, diet_type = _forbidden_codes(sb, user_id, codes)
    swap.forbidden = against_diet | allergic
    if len(swap.requested) < len(codes):
        return swap.refuse("unknown_dish")

    def names(which: set) -> list[str]:
        return [d.name for d in swap.requested if d.code in which]

    if against_diet:
        return swap.refuse("diet", diet_message(names(against_diet), diet_type))
    if allergic:
        return swap.refuse("allergy", allergy_message(names(allergic)))
    if swap.kept & set(codes):
        return swap.refuse("already_in_meal", already_in_meal_message(names(swap.kept)))

    quantities = choose_portions(swap.requested, swap.budget)
    if quantities is None:
        return swap.refuse("over_budget", over_budget_message(swap.requested, swap.budget))
    swap.quantities = quantities
    return swap


def _substitutes(base: list[Dish], i: int, pool: list[Dish], budget: Budget) -> list[tuple]:
    """(distance, dishes, quantities) for `base` with dish i changed for one of
    the same kind, the closest to the budget first."""
    target = base[i]
    others = base[:i] + base[i + 1:]
    taken = {d.code for d in others}
    near = [
        d for d in pool
        if d.category == target.category and d.code not in taken
        and not over_limits([*others, d], smallest_portions([*others, d]), budget)
    ]
    near.sort(key=lambda d: (abs(d.kcal - target.kcal) + abs(d.gl - target.gl), d.code))
    found = []
    for dish in near[:20]:
        dishes = base[:i] + [dish] + base[i + 1:]
        quantities = choose_portions(dishes, budget)
        if quantities:
            found.append((distance(dishes, quantities, budget), dishes, quantities))
    return sorted(found, key=lambda f: (f[0], f[1][i].code))


def _alternatives(sb, user_id: str, swap: _Swap) -> list[SwapAlternative]:
    """Combinations that would be accepted: what they asked for with one dish
    changed, then fewer of those dishes, then the planned meal with one dish
    changed, and failing all of those any one dish that fits."""
    categories = sorted({d.category for d in swap.requested + swap.replaced if d.category})
    # The plan also uses kinds of dish they did not pick at onboarding (yoghurt,
    # say); those can be offered back in their place.
    eligible = _fetch_eligible_codes(sb, user_id, tuple(sorted({d.category for d in swap.replaced if d.category})))
    used = {d.code for d in swap.requested + swap.replaced} | swap.kept
    rows = [
        r for r in fetch_all_rows(lambda: (
            sb.table("Recipe").select(_RECIPE_COLUMNS).in_("Recipe_Category", categories).order("Recipe_Code")
        ))
        if str(r["Recipe_Code"]).strip().upper() in eligible and str(r["Recipe_Code"]) not in used
    ] if categories else []
    pool = [d for d in _load_dishes(sb, [r["Recipe_Code"] for r in rows], rows).values() if d.has_energy]

    found: list[tuple[list[Dish], list[float]]] = []
    seen = {frozenset(d.code for d in swap.replaced)}   # what they already have

    def add(dishes: list[Dish], quantities: Optional[list[float]]) -> bool:
        key = frozenset(d.code for d in dishes)
        if not quantities or key in seen or key & (swap.forbidden | swap.kept):
            return False
        seen.add(key)
        found.append((dishes, quantities))
        return True

    asked = swap.requested
    for i in range(len(asked)):
        for _, dishes, quantities in _substitutes(asked, i, pool, swap.budget):
            if add(dishes, quantities):
                break
    if len(asked) > 1:
        for i in range(len(asked)):
            fewer = asked[:i] + asked[i + 1:]
            add(fewer, choose_portions(fewer, swap.budget))
    planned = [_substitutes(swap.replaced, i, pool, swap.budget) for i in range(len(swap.replaced))]
    for rank in range(_MAX_ALTERNATIVES):
        for options in planned:
            if rank < len(options):
                add(*options[rank][1:])

    def filling(option) -> bool:
        return totals(*option)[1] >= _SUGGESTION_FLOOR * swap.budget.kcal

    chosen = [o for o in found if filling(o)]
    if not chosen:
        singles = []
        for dish in _load_dishes(sb, [c for c in sorted(eligible) if c not in used]).values():
            quantities = choose_portions([dish], swap.budget) if dish.has_energy else None
            if quantities:
                singles.append((distance([dish], quantities, swap.budget), dish.code, dish, quantities))
        kinds: set[str] = set()
        for _, _, dish, quantities in sorted(singles, key=lambda o: o[:2]):
            if dish.category not in kinds and add([dish], quantities):
                kinds.add(dish.category)
            if len(kinds) == _MAX_ALTERNATIVES:
                break
        chosen = [o for o in found if filling(o)] or found

    result = []
    for dishes, quantities in chosen[:_MAX_ALTERNATIVES]:
        gl, kcal = totals(dishes, quantities)
        result.append(SwapAlternative(
            text=combination_text(dishes, quantities),
            items=[_swap_item(d, q) for d, q in zip(dishes, quantities)],
            gl=round(gl, 2),
            energy_kcal=round(kcal, 1),
        ))
    return result


def _replace_rows(sb, table: str, old_pkeys: list, new_rows: list[dict]) -> None:
    """Add the new rows before removing the old, so a failure leaves the meal as
    it was. Raises when the change could not be made."""
    inserted = sb.table(table).insert(new_rows).execute().data or []
    if not old_pkeys:
        return
    try:
        sb.table(table).delete().in_("Pkey", old_pkeys).execute()
    except Exception:
        added = [r["Pkey"] for r in inserted if r.get("Pkey") is not None]
        if added:
            sb.table(table).delete().in_("Pkey", added).execute()
        raise


def _save_swap(
    sb, user_id: str, date: str, meal_slot: MealSlot, swap: _Swap, whole_slot: bool
) -> bool:
    timings = SLOT_TO_TIMINGS[meal_slot]
    first = swap.slot_rows[0]
    plan_id = first.get("plan_id")
    pairs = list(zip(swap.requested, swap.quantities))
    old_pkeys = [
        r["Pkey"] for r in swap.slot_rows
        if whole_slot or str(r.get("Food_Name_desc") or "") in swap.replaced_set
    ]

    try:
        _replace_rows(sb, "Recommendation", old_pkeys, [
            {
                "user_id": user_id,
                "plan_id": plan_id,
                "onboarding_id": first.get("onboarding_id"),
                "WeekNo": first.get("WeekNo"),
                "Date": date,
                "Timings": timings,
                "Food_Name": dish.name,
                "Food_Name_desc": dish.code,
                # The absolute amount in the recipe's own unit, as plan-generated
                # rows store it (_fetch_slot_gl and the KPIs read it that way).
                "Food_Qty": dish.amount(q),
                "R_desc": dish.unit,
                "Energy_kcal": round(q * dish.kcal, 1),
            }
            for dish, q in pairs
        ])
    except Exception:
        logger.exception("Could not save swap for user_id=%s on %s %s", user_id, date, timings)
        return False

    # FinalSummary mirrors the meal for GET /plan/daily (GL and weight). The meal
    # itself is saved by now. RecommendationsBackup stays as the original plan.
    if not plan_id:
        return True
    try:
        old_summary = (
            sb.table("FinalSummary").select("Pkey")
            .eq("user_id", user_id).eq("plan_id", plan_id).eq("Date", date).eq("Meal_Time", timings)
            .in_("Recipe_Code", list(swap.replaced_set))
            .execute()
        ).data or []
        _replace_rows(sb, "FinalSummary", [r["Pkey"] for r in old_summary], [
            {
                "plan_id": plan_id,
                "user_id": user_id,
                "Date": date,
                "Meal_Time": timings,
                "Recipe_Code": dish.code,
                "Recipe_Name": dish.name,
                "Optimal_proportion": q,
                "Recipe_weight_optimal_g": round(dish.weight_g * q, 2) if dish.weight_g else None,
                "Energy_ENERC_Kcal": round(q * dish.kcal, 1),
                "GL": round(q * dish.gl, 2),
            }
            for dish, q in pairs
        ])
        # One total for the slot on every row, whichever a reader picks first.
        new_meal_gl = round(swap.slot_gl - swap.budget.gl + totals(swap.requested, swap.quantities)[0], 2)
        sb.table("FinalSummary").update({"Meal_GL": new_meal_gl}).eq("user_id", user_id).eq(
            "plan_id", plan_id
        ).eq("Date", date).eq("Meal_Time", timings).execute()
    except Exception:
        logger.exception("Could not update FinalSummary for swap, user_id=%s", user_id)
    return True


def _make_swap(
    sb, user_id: str, date: str, meal_slot: MealSlot, recipe_codes: List[str],
    original_recipe_codes: List[str] | None,
) -> _Swap:
    swap = _check_swap(sb, user_id, date, meal_slot, recipe_codes, original_recipe_codes)
    if swap.reason is None and not _save_swap(
        sb, user_id, date, meal_slot, swap, whole_slot=not original_recipe_codes
    ):
        swap.refuse("save_failed")
    logger.info(
        "swap user_id=%s %s %s requested=%s: %s",
        user_id, date, meal_slot.value, recipe_codes, swap.reason or "saved",
    )
    return swap


def request_on_demand_replacement(
    user_id: str,
    date: str,
    meal_slot: MealSlot,
    recipe_codes: List[str],
    original_recipe_codes: List[str] | None = None,
) -> OnDemandReplacementResponse:
    """
    v1: swap in the requested recipes if some quantities of them stay within the
    calorie and GL budget of the dishes they replace, and write the meal.

    original_recipe_codes names the dishes to replace; without it the whole slot
    is replaced. Quantities in the answer are proportions of a portion.
    """
    swap = _make_swap(get_supabase(), user_id, date, meal_slot, recipe_codes, original_recipe_codes)
    if swap.reason:
        return OnDemandReplacementResponse(possible=False)
    return OnDemandReplacementResponse(possible=True, combination=[
        RecipeWithQty(
            recipe_code=d.code, recipe_name=d.name, quantity=q, unit=d.unit, gl=round(d.gl * q, 2)
        )
        for d, q in zip(swap.requested, swap.quantities)
    ])


def _swap_item(dish: Dish, quantity: float) -> SwapItem:
    return SwapItem(
        **_item(dish, quantity).model_dump(),
        energy_kcal=round(dish.kcal * quantity, 1) if dish.has_energy else None,
    )


def request_swap(
    user_id: str,
    date: str,
    meal_slot: MealSlot,
    recipe_codes: List[str],
    original_recipe_codes: List[str] | None = None,
) -> SwapResponse:
    """
    v2: the same swap, with absolute quantities, and when it cannot be done, why
    in words a participant can read and what would be accepted instead.
    """
    sb = get_supabase()
    swap = _make_swap(sb, user_id, date, meal_slot, recipe_codes, original_recipe_codes)
    if swap.reason is None:
        return SwapResponse(
            possible=True,
            combination=[_swap_item(d, q) for d, q in zip(swap.requested, swap.quantities)],
        )
    alternatives: list[SwapAlternative] = []
    if swap.reason in ("over_budget", "diet", "allergy", "already_in_meal", "unknown_dish"):
        try:
            alternatives = _alternatives(sb, user_id, swap)
        except Exception:
            logger.exception("Could not work out swap alternatives for user_id=%s", user_id)
    return SwapResponse(possible=False, reason=swap.reason, message=swap.message, alternatives=alternatives)
