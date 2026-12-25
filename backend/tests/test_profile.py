"""PUT /user/profile: what counts as a change."""

from unittest.mock import MagicMock, patch

from models.schemas import UserProfileUpdateRequest
from routers import profile


def _updates(**body):
    """Table name -> what was written to it."""
    tables = {}
    sb = MagicMock()
    sb.table.side_effect = lambda name: tables.setdefault(name, MagicMock())
    with patch.object(profile, "get_supabase", return_value=sb), \
         patch.object(profile, "get_profile", return_value=None):
        profile.update_profile(UserProfileUpdateRequest(**body), user_id="u")
    return {name: t.update.call_args.args[0] for name, t in tables.items() if t.update.called}


def test_blank_text_and_zero_numbers_change_nothing():
    """The shipped app sends these for anything not set; a blank time was a 500."""
    assert _updates(
        age=0, weight=0, height=0, hba1c=0, gender="", activity_level="", diet_restrictions="",
        dietary_type="", breakfast_time="", lunch_time="", dinner_time=" ",
    ) == {}


def test_one_meal_time_can_be_saved_while_the_others_are_unset():
    assert _updates(age=30, breakfast_time="", lunch_time="13:00:00", dinner_time="") == {
        "BE_Basic_Details": {"Age": 30},
        "BE_Preference_onboarding_details": {"lunch_time": "1970-01-01T13:00:00+00:00"},
    }


def test_an_empty_list_still_clears_it():
    assert _updates(non_veg_days=[]) == {"BE_Preference_onboarding_details": {"non_veg_days": []}}
