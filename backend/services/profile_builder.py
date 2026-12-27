"""Builds the profile dict that Functions_Base expects from BE_Basic_Details and BE_Preference_onboarding_details."""

from typing import Optional
from core.supabase import get_supabase
from services.food_rules import DIET_WORDS, diet_type_for


# Maps (gender_prefix, activity_level) → BaseEar/BaseTul column name
_ACTIVITY_MAP = {
    "sedentary": "sedentary",
    "lightly active": "moderate",
    "moderately active": "moderate",
    "very active": "heavy",
    "extra active": "heavy",
}


def _get_age_group_col(gender: str, activity: str) -> str:
    gender_prefix = "Women" if (gender or "").strip().lower().startswith("f") else "Men"
    activity_key = (activity or "").strip().lower()
    level = _ACTIVITY_MAP.get(activity_key, "moderate")
    return f"{gender_prefix}_{level}"


def build_profile(user_id: str, onboarding_id: str | None = None) -> Optional[dict]:
    """
    Fetch user details from Supabase and return a profile dict
    compatible with Functions_Base.run() and optimize_weekly_menu_with_constraints().
    Returns None if no basic details found for the user.
    """
    supabase = get_supabase()

    bd_query = supabase.table("BE_Basic_Details").select("*").eq("user_id", user_id)
    if onboarding_id:
        bd_query = bd_query.eq("onboarding_id", onboarding_id)
    bd_resp = bd_query.order("created_at", desc=True).limit(1).execute()
    if not bd_resp.data:
        return None

    bd = bd_resp.data[0]

    age = bd.get("Age")
    gender = bd.get("Gender")
    weight = bd.get("Weight")
    height = bd.get("Height")
    hba1c = bd.get("Hba1c")
    activity = bd.get("Activity_levels")

    pref_query = (
        supabase.table("BE_Preference_onboarding_details")
        .select("dietary_type, diet_restrictions, breakfast_time, lunch_time, dinner_time, non_veg_types, non_veg_days")
        .eq("user_id", user_id)
    )
    if onboarding_id:
        pref_query = pref_query.eq("onboarding_id", onboarding_id)
    pref_details_resp = pref_query.order("created_at", desc=True).limit(1).execute()
    pref_row = pref_details_resp.data[0] if pref_details_resp.data else {}

    # Prefer dietary_type (new field); fall back to diet_restrictions for old
    # rows, which also holds words that are not diets ("gluten free").
    diet_type = diet_type_for(pref_row.get("dietary_type"))
    if diet_type is None:
        older = diet_type_for(pref_row.get("diet_restrictions"))
        diet_type = older if older in DIET_WORDS.values() else None

    breakfast_time = pref_row.get("breakfast_time")
    lunch_time     = pref_row.get("lunch_time")
    dinner_time    = pref_row.get("dinner_time")
    non_veg_types  = pref_row.get("non_veg_types") or []
    non_veg_days   = pref_row.get("non_veg_days") or []

    bmi = None
    if height and height > 0 and weight and weight > 0:
        height_m = height / 100.0
        bmi = round(weight / (height_m ** 2), 1)

    age_group_col = _get_age_group_col(gender, activity)

    return {
        "age": age,
        "gender": gender,
        "weight": weight,
        "height": height,
        "bmi": bmi,
        "hba1c": hba1c,
        "activity_levels": activity,
        "diet_type": diet_type,
        "non_veg_types": non_veg_types,
        "non_veg_days": non_veg_days,
        "age_group_col": age_group_col,
        "breakfast_time": breakfast_time,
        "lunch_time": lunch_time,
        "dinner_time": dinner_time,
    }
