import logging
import uuid
from datetime import date as date_type
from typing import Optional

from core.supabase import get_supabase
from models.schemas import IntensityLevel

logger = logging.getLogger("backend.services.activity")


# Resting energy, kcal a day = (slope * weight_kg + constant) * factor: the
# ICMR-NIN equations by sex and age band (upper age, slope, constant).
_RESTING = {
    "Male": (0.90, [(30, 15.1, 692.2), (60, 11.5, 873.0), (None, 11.7, 587.7)]),
    "Female": (0.91, [(30, 14.8, 486.6), (60, 8.1, 845.6), (None, 9.1, 658.5)]),
}
_RATIO_COLUMN = {"Male": "par_male", "Female": "par_female"}


def resting_kcal_per_min(age, sex, weight_kg) -> Optional[float]:
    """None without an adult's age, a sex the equations cover and a weight."""
    equation = _RESTING.get(sex)
    if not equation or not age or age < 18 or not weight_kg or weight_kg <= 0:
        return None
    factor, bands = equation
    slope, constant = next((s, c) for upper, s, c in bands if upper is None or age < upper)
    return (slope * weight_kg + constant) * factor / 1440


def activity_options(user_id: str) -> list[dict]:
    """The activities, each with the kcal this person burns in a minute of it:
    the activity's ratio for their sex times their resting energy, as SODIET
    works it out. An activity with no female ratio uses the male one. Without a
    ratio or a complete profile the stored energy_per_min is returned."""
    sb = get_supabase()
    rows = sb.table("physical_activities").select("*").order("pa_name").execute().data or []
    basic = (
        sb.table("BE_Basic_Details").select("Age, Gender, Weight").eq("user_id", user_id)
        .order("created_at", desc=True).limit(1).execute().data
    )
    profile = basic[0] if basic else {}
    logged = (
        sb.table("user_weight_log").select("weight_kg").eq("user_id", user_id)
        .order("date", desc=True).limit(1).execute().data
    )
    weight = (logged[0].get("weight_kg") if logged else None) or profile.get("Weight")
    sex = str(profile.get("Gender") or "").strip().title()
    resting = resting_kcal_per_min(profile.get("Age"), sex, weight)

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
