import logging
import uuid
from datetime import date as date_type
from typing import Optional

from core.supabase import get_supabase
from models.schemas import IntensityLevel

logger = logging.getLogger("backend.services.activity")


_RATIO_COLUMN = {"Male": "par_male", "Female": "par_female"}


def resting_kcal_per_min(age, sex, height_cm, weight_kg) -> Optional[float]:
    """BMR by Mifflin-St Jeor, a minute's worth: the formula the meal planner
    uses (Functions_Base, routers/kpi.py), so there is one BMR everywhere.
    None without an adult's age, a sex, a height and a weight."""
    try:
        age, height_cm, weight_kg = float(age), float(height_cm), float(weight_kg)
    except (TypeError, ValueError):
        return None
    if sex not in _RATIO_COLUMN or age < 18 or height_cm <= 0 or weight_kg <= 0:
        return None
    bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age + (5 if sex == "Male" else -161)
    return bmr / 1440


def activity_options(user_id: str) -> list[dict]:
    """The activities, each with the kcal this person burns in a minute of it:
    the activity's ratio for their sex times their resting energy. An activity with no female ratio uses the male one. Without a
    ratio or a complete profile the stored energy_per_min is returned."""
    sb = get_supabase()
    rows = sb.table("physical_activities").select("*").order("pa_name").execute().data or []
    basic = (
        sb.table("BE_Basic_Details").select("Age, Gender, Height, Weight").eq("user_id", user_id)
        .order("created_at", desc=True).limit(1).execute().data
    )
    profile = basic[0] if basic else {}
    sex = str(profile.get("Gender") or "").strip().title()
    # The profile's height and weight, as the planner reads them.
    resting = resting_kcal_per_min(
        profile.get("Age"), sex, profile.get("Height"), profile.get("Weight")
    )

    options = []
    for row in rows:
        ratio = row.get(_RATIO_COLUMN.get(sex, ""))
        if ratio is None and sex == "Female":
            ratio = row.get("par_male")
        energy = row.get("energy_per_min")
        if resting and ratio:
            energy = round(float(ratio) * resting, 2)
        options.append({"id": row.get("id"), "pa_name": row.get("pa_name"), "energy_per_min": energy})
    return options


def log_activity(
    user_id: str,
    pa_name: str,
    duration_min: int,
    intensity: IntensityLevel,
    date: str | None = None,
) -> str:
    """Insert an activity log row. Returns the new row ID."""
    activity_id = str(uuid.uuid4())
    get_supabase().table("user_physical_activity_recall").insert(
        {
            "ID": activity_id,
            "UID": user_id,
            "PA_Name": pa_name,
            "Duration": duration_min,
            "Date": date or str(date_type.today()),
            "intensity": intensity.value,
        }
    ).execute()
    return activity_id
