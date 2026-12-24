import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from core.auth import get_current_user
from core.supabase import get_supabase
from services import photo_meals
from services.data_loader import _fetch_cached
from services.profile_builder import build_profile
from services.recall import fetch_base_gl_map, fetch_portion_map, gl_for_quantity

router = APIRouter(prefix="/kpi", tags=["kpi"])
logger = logging.getLogger("backend.routers.kpi")

# Same nutrient set build_weekly_nutrient_summary() (routers/plan.py) reports on,
# kept identical so the two summaries stay directly comparable.
NUTRIENT_COLS = [
    "Energy_ENERC_Kcal", "Protein_PROTCNT_g", "TotalFat_FATCE_g", "TotalDietaryFibre_FIBTG_g",
    "CalciumCa_CA_mg", "ZincZn_ZN_mg", "IronFe_FE_mg", "MagnesiumMg_MG_mg", "VA_RAE_mcg",
    "TotalFolatesB9_FOLSUM_mcg", "VB12_mcg", "ThiamineB1_THIA_mg", "RiboflavinB2_RIBF_mg",
    "NiacinB3_NIA_mg", "TotalB6A_VITB6A_mg", "TotalAscorbicAcid_VITC_mg",
    "Carbohydrate_g", "Sodium_mg", "VITE_mg", "PhosphorusP_mg", "PotassiumK_mg", "Cholesterol_mg",
]

# Display name + unit for each nutrient column, e.g. "Protein (g)".
NUTRIENT_LABELS = {
    "Energy_ENERC_Kcal": "Energy (kcal)",
    "Protein_PROTCNT_g": "Protein (g)",
    "TotalFat_FATCE_g": "Fat (g)",
    "TotalDietaryFibre_FIBTG_g": "Dietary Fibre (g)",
    "CalciumCa_CA_mg": "Calcium (mg)",
    "ZincZn_ZN_mg": "Zinc (mg)",
    "IronFe_FE_mg": "Iron (mg)",
    "MagnesiumMg_MG_mg": "Magnesium (mg)",
    "VA_RAE_mcg": "Vitamin A (mcg)",
    "TotalFolatesB9_FOLSUM_mcg": "Folate / B9 (mcg)",
    "VB12_mcg": "Vitamin B12 (mcg)",
    "ThiamineB1_THIA_mg": "Vitamin B1 / Thiamine (mg)",
    "RiboflavinB2_RIBF_mg": "Vitamin B2 / Riboflavin (mg)",
    "NiacinB3_NIA_mg": "Vitamin B3 / Niacin (mg)",
    "TotalB6A_VITB6A_mg": "Vitamin B6 (mg)",
    "TotalAscorbicAcid_VITC_mg": "Vitamin C (mg)",
    "Carbohydrate_g": "Carbohydrate (g)",
    "Sodium_mg": "Sodium (mg)",
    "VITE_mg": "Vitamin E (mg)",
    "PhosphorusP_mg": "Phosphorus (mg)",
    "PotassiumK_mg": "Potassium (mg)",
    "Cholesterol_mg": "Cholesterol (mg)",
}

# Nutrient column -> BaseEar "Nutrients_name" row. Only nutrients with an EAR
# entry get a Daily_Requirement / Percent_Requirement_Met; the rest are reported
# achieved-only, mirroring build_weekly_nutrient_summary's recipe_to_ear_name map.
_NUTRIENT_TO_EAR_NAME = {
    "Energy_ENERC_Kcal": "Energy",
    "Protein_PROTCNT_g": "Protein",
    "TotalFat_FATCE_g": "Fat",
    "TotalDietaryFibre_FIBTG_g": "Dietary_Fibre",
    "CalciumCa_CA_mg": "Calcium",
    "ZincZn_ZN_mg": "Zinc",
    "IronFe_FE_mg": "Iron",
    "MagnesiumMg_MG_mg": "Magnesium",
    "VA_RAE_mcg": "VA",
    "TotalFolatesB9_FOLSUM_mcg": "Folate",
    "VB12_mcg": "VB12",
    "ThiamineB1_THIA_mg": "VB1",
    "RiboflavinB2_RIBF_mg": "VB2",
    "NiacinB3_NIA_mg": "VB3",
    "TotalB6A_VITB6A_mg": "VB6",
    "TotalAscorbicAcid_VITC_mg": "VC",
}

# Carbohydrate has no direct EAR row in BaseEar — it's conventionally set as a
# share of total energy rather than an absolute nutrient requirement.
CARB_ENERGY_FRACTION = 0.5   # 50% of daily energy from carbs
CARB_KCAL_PER_G = 4.0

_PAL_BY_ACTIVITY_LEVEL = {
    "Sedentary": 1.2,
    "Lightly Active": 1.375,
    "Moderately Active": 1.55,
    "Very Active": 1.725,
    "Extra Active": 1.9,
}


def _norm_key(value) -> str:
    return str(value).strip().lower().replace(" ", "").replace("_", "")


def _daily_energy_requirement(profile: dict) -> Optional[float]:
    """Mifflin-St Jeor BMR * activity PAL, matching Functions_Base._get_weekly_requirement_maps."""
    try:
        height = float(profile.get("height"))
        age = float(profile.get("age"))
        weight = float(profile.get("weight"))
    except (TypeError, ValueError):
        return None
    sex = str(profile.get("gender") or "")
    bmr = 10 * weight + 6.25 * height - 5 * age + (5 if sex.lower() == "male" else -161)
    pal = _PAL_BY_ACTIVITY_LEVEL.get(str(profile.get("activity_levels") or "").strip(), 1.2)
    return bmr * pal


def _daily_ear_map(profile: dict) -> dict:
    """Per-day nutrient requirements (EAR) for the user's age/gender/activity group."""
    ear_df = _fetch_cached("BaseEar")
    age_group_col = profile.get("age_group_col")
    if ear_df.empty or not age_group_col or age_group_col not in ear_df.columns:
        return {}

    ear_lookup: dict = {}
    for _, row in ear_df.iterrows():
        try:
            v = float(row.get(age_group_col))
        except (TypeError, ValueError):
            continue
        ear_lookup[_norm_key(row.get("Nutrients_name"))] = v

    daily_min: dict = {}
    for col, ear_name in _NUTRIENT_TO_EAR_NAME.items():
        key = _norm_key(ear_name)
        if key in ear_lookup:
            daily_min[col] = ear_lookup[key]

    energy = _daily_energy_requirement(profile)
    if energy is not None:
        daily_min["Energy_ENERC_Kcal"] = energy
        daily_min["Carbohydrate_g"] = (CARB_ENERGY_FRACTION * energy) / CARB_KCAL_PER_G

    return daily_min


def build_daily_nutrient_summary(user_id: str, target_date: str) -> list[dict]:
    """DietRecall equivalent of build_weekly_nutrient_summary (routers/plan.py).

    Sums the nutrients of what the user actually logged as eaten on target_date
    and compares each against their daily EAR requirement.
    """
    sb = get_supabase()

    profile = build_profile(user_id)
    daily_min = _daily_ear_map(profile) if profile else {}

    recall_rows = (
        sb.table("DietRecall")
        .select("ID, Food_Name_desc, Food_Qty, Energy_Kcal")
        .eq("user_id", user_id)
        .eq("Date", target_date)
        .execute()
        .data
    ) or []

    # Skipped meals carry no recipe code (services/recall.py only sets
    # Food_Name_desc when a recipe was actually eaten or substituted).
    eaten = [r for r in recall_rows if r.get("Food_Name_desc")]

    # A dish read from a photo has no recipe code until it is matched. The
    # phone's energy figure still counts; its other nutrients are unknown.
    uncoded = [r for r in recall_rows if not r.get("Food_Name_desc") and r.get("Energy_Kcal") is not None]
    photo_ids = photo_meals.row_ids(user_id, sb) if uncoded else set()
    phone_kcal = sum(float(r["Energy_Kcal"]) for r in uncoded if r.get("ID") in photo_ids)

    if not eaten and not phone_kcal:
        rows = []
        for col in NUTRIENT_COLS:
            req = daily_min.get(col)
            rows.append({
                "Nutrient": NUTRIENT_LABELS[col],
                "Requirement": req,
                "Intake": 0.0,
                "% Met": 0.0 if req else None,
            })
        return rows

    recipe_codes = list({r["Food_Name_desc"] for r in eaten})
    # NUTRIENT_COLS minus Energy_ENERC_Kcal, which Recipe stores in kJ.
    recipe_nutrient_cols = [c for c in NUTRIENT_COLS if c != "Energy_ENERC_Kcal"]
    recipe_resp = (
        sb.table("Recipe")
        .select("Recipe_Code, Energy_ENERC_KJ, " + ", ".join(recipe_nutrient_cols))
        .in_("Recipe_Code", recipe_codes)
        .execute()
    )
    recipe_map = {r["Recipe_Code"]: r for r in (recipe_resp.data or [])}

    # RecipeTagging.Portion is the recipe's canonical full-serving count (e.g.
    # "1.2 Cup") — the same unit DietRecall.Food_Qty is recorded in
    # (services/recommendation_writer.py: Food_Qty = Serving_fraction * Portion).
    # Recipe's nutrient columns are defined per that one full Portion, so
    # Food_Qty / Portion recovers the eaten fraction to scale them by.
    tag_resp = (
        sb.table("RecipeTagging")
        .select("Recipe_Code, Portion")
        .in_("Recipe_Code", recipe_codes)
        .execute()
    )
    portion_map = {t["Recipe_Code"]: t.get("Portion") for t in (tag_resp.data or [])}

    totals = {col: 0.0 for col in NUTRIENT_COLS}
    totals["Energy_ENERC_Kcal"] = phone_kcal
    for r in eaten:
        code = r["Food_Name_desc"]
        recipe = recipe_map.get(code)
        if not recipe:
            continue
        try:
            base_portion = float(portion_map.get(code))
            food_qty = float(r.get("Food_Qty"))
            prop = food_qty / base_portion if base_portion > 0 else 1.0
        except (TypeError, ValueError):
            prop = 1.0

        totals["Energy_ENERC_Kcal"] += (float(recipe.get("Energy_ENERC_KJ") or 0) / 4.184) * prop
        for col in recipe_nutrient_cols:
            val = recipe.get(col)
            if val is not None:
                totals[col] += float(val) * prop

    rows = []
    for col in NUTRIENT_COLS:
        req = daily_min.get(col)
        ach = totals[col]
        pct = (100.0 * ach / req) if req else None
        rows.append({
            "Nutrient": NUTRIENT_LABELS[col],
            "Requirement": round(req, 1) if req is not None else None,
            "Intake": round(ach, 2),
            "% Met": round(pct, 1) if pct is not None else None,
        })
    return rows


MEAL_SLOTS = ["breakfast", "lunch", "dinner", "snacks"]
# DietRecall.meal_slot is lowercase; FinalSummary.Meal_Time is capitalized
# (same convention as models.schemas.SLOT_TO_TIMINGS).
_SLOT_TIMINGS_TO_MEAL_SLOT = {"Breakfast": "breakfast", "Lunch": "lunch", "Dinner": "dinner", "Snacks": "snacks"}

# How many days of DietRecall history to weight into the "usual GL for this
# meal slot" trend figure.
GL_TREND_WINDOW_DAYS = 14


def _planned_gl_by_meal(sb, user_id: str, plan_id: Optional[str], target_date: str) -> dict:
    """Sum planned GL per meal slot from FinalSummary for one date."""
    if not plan_id:
        return {slot: None for slot in MEAL_SLOTS}
    rows = (
        sb.table("FinalSummary")
        .select("Meal_Time, GL")
        .eq("user_id", user_id)
        .eq("plan_id", plan_id)
        .eq("Date", target_date)
        .execute()
        .data
    ) or []
    totals = {slot: 0.0 for slot in MEAL_SLOTS}
    seen = {slot: False for slot in MEAL_SLOTS}
    for r in rows:
        slot = _SLOT_TIMINGS_TO_MEAL_SLOT.get(str(r.get("Meal_Time", "")).strip())
        if slot is None or r.get("GL") is None:
            continue
        totals[slot] += float(r["GL"])
        seen[slot] = True
    return {slot: (round(totals[slot], 2) if seen[slot] else None) for slot in MEAL_SLOTS}


def _actual_gl_by_meal(sb, user_id: str, target_date: str) -> dict:
    """Sum actual (DietRecall) GL per meal slot for one date."""
    rows = (
        sb.table("DietRecall")
        .select("meal_slot, GL")
        .eq("user_id", user_id)
        .eq("Date", target_date)
        .execute()
        .data
    ) or []
    totals = {slot: 0.0 for slot in MEAL_SLOTS}
    seen = {slot: False for slot in MEAL_SLOTS}
    for r in rows:
        slot = str(r.get("meal_slot", "")).strip().lower()
        if slot not in totals or r.get("GL") is None:
            continue
        totals[slot] += float(r["GL"])
        seen[slot] = True
    return {slot: (round(totals[slot], 2) if seen[slot] else None) for slot in MEAL_SLOTS}


def _gl_energy_daily_totals(sb, user_id: str, target_date: str) -> tuple:
    """Sum GL and Energy per (date, meal_slot) over the GL_TREND_WINDOW_DAYS days
    before target_date. Shared source of truth for both the per-meal-slot and
    the per-day weighted-average GL figures, so they're derived from the same
    underlying recall data instead of independent (and inconsistent) queries."""
    target = date.fromisoformat(target_date)
    start = target - timedelta(days=GL_TREND_WINDOW_DAYS)
    rows = (
        sb.table("DietRecall")
        .select("Date, meal_slot, GL, Energy_Kcal")
        .eq("user_id", user_id)
        .gte("Date", str(start))
        .lt("Date", target_date)
        .execute()
        .data
    ) or []

    # Sum GL and Energy per (date, meal_slot) first — a single meal can have
    # multiple recall rows (e.g. main + side).
    daily_gl: dict = {}
    daily_energy: dict = {}
    for r in rows:
        d = (r.get("Date") or "")[:10]
        slot = str(r.get("meal_slot", "")).strip().lower()
        if not d or slot not in MEAL_SLOTS:
            continue
        key = (d, slot)
        if r.get("GL") is not None:
            daily_gl[key] = daily_gl.get(key, 0.0) + float(r["GL"])
        if r.get("Energy_Kcal") is not None:
            daily_energy[key] = daily_energy.get(key, 0.0) + float(r["Energy_Kcal"])
    return daily_gl, daily_energy


def _planned_gl_energy_daily_totals(sb, user_id: str, target_date: str) -> tuple:
    """Sum PLANNED (menu) GL and Energy per (date, meal_slot) over the same
    GL_TREND_WINDOW_DAYS window as _gl_energy_daily_totals, sourced from
    RecommendationsBackup rather than Recommendation — RecommendationsBackup
    is an immutable snapshot of every plan ever written (see
    services/recommendation_writer.write_recommendations), so a 14-day lookback
    still works even after older weeks have rolled off the live Recommendation
    table. Same row format as Recommendation (Food_Name_desc = Recipe_Code,
    Food_Qty, Timings, Energy_kcal).

    RecommendationsBackup doesn't store GL directly — only Food_Qty and
    Energy_kcal — so GL is derived the same way DietRecall's actual GL is
    (services/recall.py): base GL per recipe scaled by the eaten fraction
    (Food_Qty / RecipeTagging.Portion), keeping planned and actual GL
    directly comparable.
    """
    target = date.fromisoformat(target_date)
    start = target - timedelta(days=GL_TREND_WINDOW_DAYS)
    rows = (
        sb.table("RecommendationsBackup")
        .select("Date, Timings, Food_Name_desc, Food_Qty, Energy_kcal")
        .eq("user_id", user_id)
        .gte("Date", str(start))
        .lt("Date", target_date)
        .execute()
        .data
    ) or []

    codes = list({str(r["Food_Name_desc"]) for r in rows if r.get("Food_Name_desc")})
    base_gl_map = fetch_base_gl_map(sb, codes)
    portion_map = fetch_portion_map(sb, codes)

    daily_gl: dict = {}
    daily_energy: dict = {}
    for r in rows:
        d = (r.get("Date") or "")[:10]
        slot = _SLOT_TIMINGS_TO_MEAL_SLOT.get(str(r.get("Timings", "")).strip())
        if not d or slot is None:
            continue
        key = (d, slot)
        code = r.get("Food_Name_desc")
        gl = gl_for_quantity(base_gl_map.get(code), portion_map.get(code), r.get("Food_Qty"))
        if gl is not None:
            daily_gl[key] = daily_gl.get(key, 0.0) + gl
        if r.get("Energy_kcal") is not None:
            daily_energy[key] = daily_energy.get(key, 0.0) + float(r["Energy_kcal"])
    return daily_gl, daily_energy


def _weighted_avg_gl_by_meal(daily_gl: dict, daily_energy: dict) -> dict:
    """Energy-weighted average GL per meal slot from the shared (date, slot)
    totals: weighted_avg = Σ(GL_day * Energy_day) / Σ(Energy_day) — a day you
    ate a full meal counts more toward "your typical GL for this slot" than a
    day you barely ate. Falls back to an unweighted mean if no day has energy
    data."""
    result = {}
    for slot in MEAL_SLOTS:
        gl_values = [v for (d, s), v in daily_gl.items() if s == slot]
        if not gl_values:
            result[slot] = None
            continue
        weighted_sum = sum(gl * daily_energy.get((d, s), 0.0) for (d, s), gl in daily_gl.items() if s == slot)
        weight_total = sum(daily_energy.get((d, s), 0.0) for (d, s) in daily_gl if s == slot)
        if weight_total > 0:
            result[slot] = round(weighted_sum / weight_total, 2)
        else:
            result[slot] = round(sum(gl_values) / len(gl_values), 2)
    return result


def _weighted_avg_gl_per_day(daily_gl: dict, daily_energy: dict) -> Optional[float]:
    """Energy-weighted average of each day's TOTAL GL (summed across all meal
    slots for that day), from the same shared (date, slot) totals. Computed
    directly from per-day sums — not by averaging the four per-meal-slot
    weighted averages, since a day logged unevenly across slots (e.g. only
    breakfast+dinner, no lunch) would otherwise be double-counted or
    mis-weighted relative to a fully-logged day."""
    day_gl: dict = {}
    day_energy: dict = {}
    for (d, _s), v in daily_gl.items():
        day_gl[d] = day_gl.get(d, 0.0) + v
    for (d, _s), v in daily_energy.items():
        day_energy[d] = day_energy.get(d, 0.0) + v

    if not day_gl:
        return None
    weighted_sum = sum(gl * day_energy.get(d, 0.0) for d, gl in day_gl.items())
    weight_total = sum(day_energy.values())
    if weight_total > 0:
        return round(weighted_sum / weight_total, 2)
    return round(sum(day_gl.values()) / len(day_gl), 2)


def _gl_indicator(yesterday_value: Optional[float], avg_value: Optional[float]) -> Optional[str]:
    """Good = yesterday's GL for this slot was below the recent weighted
    average (lower GL is better for blood sugar control); Poor = above it."""
    if yesterday_value is None or avg_value is None:
        return None
    if yesterday_value < avg_value:
        return "Good"
    if yesterday_value > avg_value:
        return "Poor"
    return "Average"


def build_gl_by_meal(user_id: str, target_date: str) -> dict:
    """Per-meal-slot GL dashboard: today's planned GL (from the menu), today's
    actual GL (from DietRecall), an energy-weighted average of actual GL for
    that same slot over the past GL_TREND_WINDOW_DAYS days, an energy-weighted
    average of PLANNED GL for that slot over the same window (from
    RecommendationsBackup — what the menu had him doing vs. what he actually
    did), yesterday's actual GL, and a Good/Poor indicator comparing yesterday
    to the actual weighted average. Also includes "per_day": an energy-weighted
    average of total daily GL (all slots combined) over the same window, for
    both actual and planned."""
    sb = get_supabase()
    plan_id = _latest_plan_id(sb, user_id, target_date)
    planned = _planned_gl_by_meal(sb, user_id, plan_id, target_date)
    actual = _actual_gl_by_meal(sb, user_id, target_date)

    yesterday_date = str(date.fromisoformat(target_date) - timedelta(days=1))
    yesterday = _actual_gl_by_meal(sb, user_id, yesterday_date)

    eaten = _gl_energy_daily_totals(sb, user_id, target_date)
    menu = _planned_gl_energy_daily_totals(sb, user_id, target_date)
    return _assemble_gl_by_meal(planned, actual, yesterday, eaten, menu)


def _assemble_gl_by_meal(planned: dict, actual: dict, yesterday: dict, eaten: tuple, menu: tuple) -> dict:
    """build_gl_by_meal's answer from what it reads; `eaten` and `menu` are the
    (GL, energy) totals per (date, slot) of the trend window."""
    daily_gl, daily_energy = eaten
    trend = _weighted_avg_gl_by_meal(daily_gl, daily_energy)
    per_day_trend = _weighted_avg_gl_per_day(daily_gl, daily_energy)

    planned_daily_gl, planned_daily_energy = menu
    planned_trend = _weighted_avg_gl_by_meal(planned_daily_gl, planned_daily_energy)
    planned_per_day_trend = _weighted_avg_gl_per_day(planned_daily_gl, planned_daily_energy)

    result = {
        slot: {
            "planned": planned[slot],
            "actual": actual[slot],
            "weighted_avg_past_14d": trend[slot],
            "weighted_avg_past_14d_planned": planned_trend[slot],
            "yesterday": yesterday[slot],
            "indicator": _gl_indicator(yesterday[slot], trend[slot]),
        }
        for slot in MEAL_SLOTS
    }
    yesterday_slot_values = [v for v in yesterday.values() if v is not None]
    yesterday_per_day = round(sum(yesterday_slot_values), 2) if yesterday_slot_values else None
    result["per_day"] = {
        "weighted_avg_past_14d": per_day_trend,
        "weighted_avg_past_14d_planned": planned_per_day_trend,
        "yesterday": yesterday_per_day,
        "indicator": _gl_indicator(yesterday_per_day, per_day_trend),
    }
    return result


def build_light_summary(user_id: str, target_date: str) -> dict:
    """What the app reads from GET /kpi, with the same numbers. The reads that
    do not depend on each other run at the same time."""
    sb = get_supabase()
    yesterday_date = str(date.fromisoformat(target_date) - timedelta(days=1))

    def planned_today() -> dict:
        return _planned_gl_by_meal(sb, user_id, _latest_plan_id(sb, user_id, target_date), target_date)

    with ThreadPoolExecutor(max_workers=6) as pool:
        nutrients = pool.submit(build_daily_nutrient_summary, user_id, target_date)
        planned = pool.submit(planned_today)
        actual = pool.submit(_actual_gl_by_meal, sb, user_id, target_date)
        eaten = pool.submit(_gl_energy_daily_totals, sb, user_id, target_date)
        menu = pool.submit(_planned_gl_energy_daily_totals, sb, user_id, target_date)
        weight = pool.submit(_latest_weight, sb, user_id)

    # Yesterday is inside the trend window, so it needs no read of its own.
    daily_gl, _ = eaten.result()
    yesterday = {
        slot: round(daily_gl[(yesterday_date, slot)], 2) if (yesterday_date, slot) in daily_gl else None
        for slot in MEAL_SLOTS
    }
    return {
        "date": target_date,
        "nutrient_summary": nutrients.result(),
        "gl_by_meal": _assemble_gl_by_meal(
            planned.result(), actual.result(), yesterday, eaten.result(), menu.result()
        ),
        "latest_weight": weight.result(),
    }


_GL_COMPLIANCE_TOLERANCE = 0.20   # ±20% band around planned GL
_GL_COMPLIANCE_FLOOR = 1.0        # minimum absolute tolerance when planned GL is near zero


def build_recipe_compliance(user_id: str) -> dict:
    """
    Compliance against everything planned in RecommendationsBackup over the
    trailing GL_TREND_WINDOW_DAYS (14) days up to (and including) yesterday,
    cross-referenced against DietRecall. Two summaries, merged per slot:

    - Occasion-level (slots_recommended / slots_logged / logging_compliance_pct):
      how many days had a plan for that slot vs how many of those days had
      ANY DietRecall entry logged at all (any identified-or-not entry counts
      — "just an entry is enough", it doesn't need to match the plan).
    - GL-level (gl_compliant_slots / gl_compliance_pct): also per (Date, slot)
      occasion, same denominator as slots_recommended (no separate "recommended"
      count — it'd just be a duplicate of slots_recommended, so it isn't
      repeated here). For each occasion, sum that day's planned GL
      (RecommendationsBackup Food_Qty scaled via the same
      fetch_base_gl_map/fetch_portion_map/gl_for_quantity pipeline
      services/recall.py and the GL trend above use) and that day's actual GL
      (sum of DietRecall.GL). The check is ONE-SIDED, not a symmetric band:
      actual GL <= planned GL is always compliant, no matter how much lower —
      eating less/lower-GL than planned is a good outcome, never a violation.
      Only actual GL EXCEEDING planned counts against it, and only past
      ±_GL_COMPLIANCE_TOLERANCE (floored at ±_GL_COMPLIANCE_FLOOR so
      near-zero-GL occasions aren't impossible to pass). An occasion with no
      DietRecall GL data at all (nothing logged, or logged but not yet
      identified/computed) is NOT compliant regardless — missing isn't the
      same as "ate less than planned," so it doesn't get the one-sided pass.

    Uses RecommendationsBackup (not Recommendation) since it's the immutable
    history of everything ever planned, unlike Recommendation which only
    holds the current/live plan.

    Window is the trailing 14 days ending yesterday (today/future dates can't
    have been complied with yet), same width as the GL trend elsewhere in
    this file.
    """
    sb = get_supabase()
    yesterday_date = date.today() - timedelta(days=1)
    yesterday = str(yesterday_date)
    start = str(yesterday_date - timedelta(days=GL_TREND_WINDOW_DAYS - 1))

    def _pct(n: int, d: int) -> Optional[float]:
        return round(n / d * 100, 1) if d else None

    empty_row = {
        "slots_recommended": 0,
        "slots_logged": 0,
        "logging_compliance_pct": None,
        "gl_compliant_slots": 0,
        "gl_compliance_pct": None,
    }

    planned_rows = (
        sb.table("RecommendationsBackup")
        .select("Date, Timings, Food_Name_desc, Food_Qty")
        .eq("user_id", user_id)
        .gte("Date", start)
        .lte("Date", yesterday)
        .execute()
        .data
    ) or []

    if not planned_rows:
        return {
            "by_meal_slot": {slot: dict(empty_row) for slot in MEAL_SLOTS},
            "overall": dict(empty_row),
        }

    recall_rows = (
        sb.table("DietRecall")
        .select("Date, meal_slot, GL")
        .eq("user_id", user_id)
        .gte("Date", start)
        .lte("Date", yesterday)
        .execute()
        .data
    ) or []

    # Any recall entry at all for a (date, slot) — identified or not.
    logged_occasions: dict[str, set] = {slot: set() for slot in MEAL_SLOTS}
    for r in recall_rows:
        slot = str(r.get("meal_slot") or "").strip().lower()
        d = r.get("Date")
        if slot in logged_occasions and d:
            logged_occasions[slot].add(str(d)[:10])

    # Actual GL summed per (date, slot) — only rows with a computed GL contribute.
    actual_gl_by_occasion: dict[tuple[str, str], float] = {}
    for r in recall_rows:
        d = r.get("Date")
        slot = str(r.get("meal_slot") or "").strip().lower()
        gl = r.get("GL")
        if not d or slot not in MEAL_SLOTS or gl is None:
            continue
        key = (str(d)[:10], slot)
        actual_gl_by_occasion[key] = actual_gl_by_occasion.get(key, 0.0) + float(gl)

    # Planned GL per recipe: base GL (per full portion) x proportion (Food_Qty / RecipeTagging.Portion).
    planned_codes = list({str(row["Food_Name_desc"]).strip() for row in planned_rows if row.get("Food_Name_desc")})
    base_gl_map = fetch_base_gl_map(sb, planned_codes)
    portion_map = fetch_portion_map(sb, planned_codes)

    planned_occasions: dict[str, set] = {slot: set() for slot in MEAL_SLOTS}
    planned_gl_by_occasion: dict[tuple[str, str], float] = {}

    for row in planned_rows:
        d = row.get("Date")
        timing = str(row.get("Timings") or "").strip()
        code = row.get("Food_Name_desc")
        if not d or not code:
            continue
        slot = _SLOT_TIMINGS_TO_MEAL_SLOT.get(timing)
        if slot is None:
            continue

        d_norm = str(d)[:10]
        code_norm = str(code).strip()
        planned_occasions[slot].add(d_norm)

        gl = gl_for_quantity(base_gl_map.get(code_norm), portion_map.get(code_norm), row.get("Food_Qty"))
        if gl is not None:
            key = (d_norm, slot)
            planned_gl_by_occasion[key] = planned_gl_by_occasion.get(key, 0.0) + gl

    # GL-compliance check per occasion — one-sided, not a symmetric band:
    # actual GL <= planned GL is ALWAYS compliant, no matter how much lower
    # (eating less/lower-GL than planned is a good outcome in a blood-sugar
    # app, never a violation). Only actual GL EXCEEDING planned counts
    # against it, and only past ±_GL_COMPLIANCE_TOLERANCE (floored at
    # ±_GL_COMPLIANCE_FLOOR). An occasion with no DietRecall GL data at all
    # (nothing logged, or logged but not yet identified/computed) is NOT
    # compliant regardless — "missing" isn't the same as "ate less than
    # planned," so it doesn't get the one-sided pass.
    gl_compliant_occasions: dict[str, set] = {slot: set() for slot in MEAL_SLOTS}
    for slot in MEAL_SLOTS:
        for d_norm in planned_occasions[slot]:
            key = (d_norm, slot)
            if key not in actual_gl_by_occasion:
                continue
            planned_gl = planned_gl_by_occasion.get(key, 0.0)
            actual_gl = actual_gl_by_occasion[key]
            if actual_gl <= planned_gl:
                gl_compliant_occasions[slot].add(d_norm)
                continue
            tolerance = max(_GL_COMPLIANCE_FLOOR, planned_gl * _GL_COMPLIANCE_TOLERANCE)
            if (actual_gl - planned_gl) <= tolerance:
                gl_compliant_occasions[slot].add(d_norm)

    by_meal_slot = {}
    for slot in MEAL_SLOTS:
        slots_recommended = len(planned_occasions[slot])
        slots_logged = len(logged_occasions[slot] & planned_occasions[slot])
        gl_compliant_slots = len(gl_compliant_occasions[slot])
        by_meal_slot[slot] = {
            "slots_recommended": slots_recommended,
            "slots_logged": slots_logged,
            "logging_compliance_pct": _pct(slots_logged, slots_recommended),
            "gl_compliant_slots": gl_compliant_slots,
            "gl_compliance_pct": _pct(gl_compliant_slots, slots_recommended),
        }

    total_slots_recommended = sum(v["slots_recommended"] for v in by_meal_slot.values())
    total_slots_logged = sum(v["slots_logged"] for v in by_meal_slot.values())
    total_gl_compliant_slots = sum(v["gl_compliant_slots"] for v in by_meal_slot.values())

    overall = {
        "slots_recommended": total_slots_recommended,
        "slots_logged": total_slots_logged,
        "logging_compliance_pct": _pct(total_slots_logged, total_slots_recommended),
        "gl_compliant_slots": total_gl_compliant_slots,
        "gl_compliance_pct": _pct(total_gl_compliant_slots, total_slots_recommended),
    }

    return {
        "by_meal_slot": by_meal_slot,
        "overall": overall,
    }


def _latest_weight(sb, user_id: str) -> Optional[dict]:
    """Most recent entry from user_weight_log (routers/weight.py), falling back
    to the onboarding profile's Weight (BE_Basic_Details) if the user has never
    logged a weight. Includes days_ago (relative to today) either way."""
    resp = (
        sb.table("user_weight_log")
        .select("weight_kg, date")
        .eq("user_id", user_id)
        .order("date", desc=True)
        .limit(1)
        .execute()
    )
    if resp.data:
        weight_kg = resp.data[0].get("weight_kg")
        log_date = resp.data[0].get("date")
        source = "weight_log"
    else:
        bd_resp = (
            sb.table("BE_Basic_Details")
            .select("Weight, created_at")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        if not bd_resp.data or bd_resp.data[0].get("Weight") is None:
            return None
        weight_kg = bd_resp.data[0]["Weight"]
        log_date = (bd_resp.data[0].get("created_at") or "")[:10] or None
        source = "profile"

    days_ago = None
    if log_date:
        try:
            days_ago = (date.today() - date.fromisoformat(log_date)).days
        except ValueError:
            days_ago = None

    return {"weight_kg": weight_kg, "date": log_date, "days_ago": days_ago, "source": source}


def _latest_plan_id(sb, user_id: str, target_date: Optional[str] = None) -> Optional[str]:
    """Return the plan_id that actually has rows for target_date.

    BE_Onboarding_Sessions.plan_id is NOT a history: it's UPDATEd keyed on
    onboarding_id, so each newly generated plan overwrites the previous
    plan_id there. Once a next-week plan has been auto-generated (day 6,
    9pm IST), that column only points at the NEW plan even while
    target_date still falls in the OLD (still-current) week, so resolving
    via that table returns an empty result for a date that does have data.
    Recommendation itself is the only place plan history survives, so
    resolve straight from it. Falls back to the latest plan_id from
    BE_Onboarding_Sessions only when no plan has any row for target_date
    (e.g. a date outside any generated week).
    """
    if target_date is not None:
        date_resp = (
            sb.table("Recommendation")
            .select("plan_id, Pkey")
            .eq("user_id", user_id)
            .eq("Date", target_date)
            .execute()
        )
        rows = date_resp.data or []
        if rows:
            # Normally exactly one plan_id covers a given date. If more than
            # one does (e.g. a regenerated plan left stale rows behind),
            # prefer the one with the highest Pkey (most recently inserted).
            return max(rows, key=lambda r: r.get("Pkey") or 0)["plan_id"]

    resp = (
        sb.table("BE_Onboarding_Sessions")
        .select("plan_id")
        .eq("user_id", user_id)
        .not_.is_("plan_id", "null")
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    return resp.data[0]["plan_id"] if resp.data else None


@router.get("")
def get_kpi(
    plan_date: Optional[str] = Query(None, description="YYYY-MM-DD, defaults to today"),
    user_id: str = Depends(get_current_user),
):
    """
    Returns blood sugar control score and today's nutrition totals
    (carbs, protein, fat, fibre) from the user's active meal plan.
    """
    sb = get_supabase()
    target_date = plan_date or str(date.today())
    plan_id = _latest_plan_id(sb, user_id, target_date)
    latest_weight = _latest_weight(sb, user_id)

    if not plan_id:
        return {
            "date": target_date,
            "blood_sugar_control_score": None,
            "gl_per_day": None,
            "nutrition": {"carbs_g": 0, "protein_g": 0, "fat_g": 0, "fibre_g": 0},
            "nutrient_summary": build_daily_nutrient_summary(user_id, target_date),
            "gl_by_meal": build_gl_by_meal(user_id, target_date),
            "recipe_compliance": build_recipe_compliance(user_id),
            "latest_weight": latest_weight,
            "message": "No plan found.",
        }

    # Fetch today's rows from FinalSummary
    summary_resp = (
        sb.table("FinalSummary")
        .select("Recipe_Code, Optimal_proportion, Carbohydrate_g, TotalDietaryFibre_FIBTG_g, GL")
        .eq("user_id", user_id)
        .eq("plan_id", plan_id)
        .eq("Date", target_date)
        .execute()
    )
    rows = summary_resp.data or []

    if not rows:
        return {
            "date": target_date,
            "blood_sugar_control_score": None,
            "gl_per_day": None,
            "nutrition": {"carbs_g": 0, "protein_g": 0, "fat_g": 0, "fibre_g": 0},
            "nutrient_summary": build_daily_nutrient_summary(user_id, target_date),
            "gl_by_meal": build_gl_by_meal(user_id, target_date),
            "recipe_compliance": build_recipe_compliance(user_id),
            "latest_weight": latest_weight,
            "message": "No meals found for this date.",
        }

    # Fetch protein + fat from Recipe for today's recipe codes
    recipe_codes = list({r["Recipe_Code"] for r in rows if r.get("Recipe_Code")})
    recipe_resp = (
        sb.table("Recipe")
        .select("Recipe_Code, Protein_PROTCNT_g, TotalFat_FATCE_g")
        .in_("Recipe_Code", recipe_codes)
        .execute()
    )
    nutrient_map = {
        r["Recipe_Code"]: {
            "protein": float(r.get("Protein_PROTCNT_g") or 0),
            "fat": float(r.get("TotalFat_FATCE_g") or 0),
        }
        for r in (recipe_resp.data or [])
    }

    # Aggregate
    total_carbs = total_fibre = total_protein = total_fat = total_gl = 0.0
    for r in rows:
        prop = float(r.get("Optimal_proportion") or 1.0)
        total_carbs  += float(r.get("Carbohydrate_g") or 0)           # already weighted in FinalSummary
        total_fibre  += float(r.get("TotalDietaryFibre_FIBTG_g") or 0)
        total_gl     += float(r.get("GL") or 0)
        rc = r.get("Recipe_Code", "")
        total_protein += nutrient_map.get(rc, {}).get("protein", 0) * prop
        total_fat     += nutrient_map.get(rc, {}).get("fat", 0) * prop

    # Blood sugar control score: 100 = perfect (GL=0), 0 = at/above daily cap (GL≥90)
    score = round(max(0.0, min(100.0, (1 - total_gl / 90.0) * 100)), 1)

    return {
        "date": target_date,
        "blood_sugar_control_score": score,
        "gl_per_day": round(total_gl, 1),
        "nutrition": {
            "carbs_g": round(total_carbs, 1),
            "protein_g": round(total_protein, 1),
            "fat_g": round(total_fat, 1),
            "fibre_g": round(total_fibre, 1),
        },
        "nutrient_summary": build_daily_nutrient_summary(user_id, target_date),
        "gl_by_meal": build_gl_by_meal(user_id, target_date),
        "recipe_compliance": build_recipe_compliance(user_id),
        "latest_weight": latest_weight,
    }
