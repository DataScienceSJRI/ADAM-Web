"""Faults found in the review of 26 December 2026, written as the behaviour
that should hold.

Each xfail is strict: once the fault is fixed the test fails, and the mark should
be removed. The cases without a mark are controls, which show the test works.
"""
from datetime import datetime
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import core.supabase
from core.auth import get_current_user
from main import app
from models.schemas import OutsideFoodSwapRequest
from services import data_loader, reaction, reminders, replacement
from services.profile_builder import build_profile
from tests.fake_db import FakeDB


def known(reason, raises=AssertionError):
    return pytest.mark.xfail(strict=True, raises=raises, reason=reason)


@pytest.fixture
def use(monkeypatch):
    """Make a FakeDB the database for every module."""
    def install(db):
        monkeypatch.setattr(core.supabase, "_client", None, raising=False)
        monkeypatch.setattr(core.supabase, "_new_client", lambda: db)
        monkeypatch.setattr(core.supabase, "create_client", lambda *a, **k: db)
        monkeypatch.setattr(data_loader, "_cache", {})
        return db
    return install


# -- diet --------------------------------------------------------------------

@pytest.mark.parametrize("chosen,expected", [
    # What the app offers (lib/core/copy/copy.dart, prefsDietTypes)
    ("Veg", "veg"), ("Non Veg", "non-veg"), ("Vegan", "vegan"), ("Ovo Veg", "ovo-veg"),
    pytest.param("Eggtarian", "egg", marks=known("B1: the app's spelling gives no diet filter")),
    # What the web offers
    ("Eggatarian", "egg"), ("Ovo veg", "ovo-veg"),
])
def test_every_diet_choice_is_understood(use, chosen, expected):
    use(FakeDB({
        "BE_Basic_Details": [{"user_id": "u", "Age": 40, "Gender": "Male", "Weight": 70, "Height": 170,
                              "Activity_levels": "Sedentary"}],
        "BE_Preference_onboarding_details": [{"user_id": "u", "dietary_type": chosen}],
    }))
    assert build_profile("u")["diet_type"] == expected


# -- allergies ---------------------------------------------------------------

def _pantry(allergy_code, **kwargs):
    recipes = ["NUTTY", "PLAIN"]
    return FakeDB({
        "Recipe": [{"Recipe_Code": c, "Recipe_Name": c} for c in recipes],
        "RecipeTagging": [{"Recipe_Code": c, "Recipe Name": c} for c in recipes],
        # An ingredient row carries its own number and the food code the web picker saves.
        "Recipes_ingredient": [
            {"Recipe_Code": "NUTTY", "Ing_Id": "660", "Food_Code": "H012", "Ingredients": "roasted peanuts"},
            {"Recipe_Code": "PLAIN", "Ing_Id": "12", "Food_Code": "A010", "Ingredients": "rice"},
        ],
        "BE_Preference_onboarding_details": [
            {"user_id": "u", "health_details": {"allergy_food_codes": [allergy_code]}}],
    }, **kwargs)


NO_DIET = {"diet_type": None}


@pytest.mark.parametrize("code", [
    "660",
    pytest.param("H012", marks=known("D1: the food code saved by the picker is not matched")),
])
def test_the_plan_leaves_out_what_the_participant_is_allergic_to(use, code):
    use(_pantry(code))
    kept = set(data_loader.load_data_from_supabase("u", NO_DIET)["recipes"]["Recipe_Code"])
    assert kept == {"PLAIN"}


@known("D2: a failed allergy lookup gives an unfiltered plan")
def test_an_unchecked_allergen_never_reaches_the_plan(use):
    use(_pantry("660", broken={"Recipes_ingredient"}))
    try:
        loaded = data_loader.load_data_from_supabase("u", NO_DIET)
    except Exception:
        return  # building no plan is the right answer
    assert "NUTTY" not in set(loaded["recipes"]["Recipe_Code"])


# -- dislikes ----------------------------------------------------------------

def _dislike_from_the_app(db):
    db.table("Recommendation").update({"Reaction": "dislike"}).eq("Pkey", 1).execute()


def _dislike_from_the_web(db):
    with patch.object(reaction, "_sync_subcategory_preference"):
        reaction.set_meal_card_reaction("u", 1, "DOSA", "Lunch", "disliked")


@pytest.mark.parametrize("dislike", [
    _dislike_from_the_app,
    pytest.param(_dislike_from_the_web, marks=known("F8: the card reaction route (unused by any screen) saves a word the filters miss")),
], ids=["app", "web"])
def test_a_disliked_dish_is_not_offered_again(use, dislike):
    db = use(FakeDB({"Recommendation": [{"Pkey": 1, "user_id": "u", "Food_Name_desc": "DOSA"}]}))
    dislike(db)
    assert "DOSA" in replacement._fetch_excluded_recipe_codes(db, "u")


# -- reminders ---------------------------------------------------------------

@pytest.mark.parametrize("stored", [
    "06:00:00",
    # What the database actually returns for this column
    pytest.param("1970-01-01T06:00:00+00:00", marks=known("M1: the chosen time is ignored")),
])
def test_a_reminder_goes_out_at_the_chosen_time(use, monkeypatch, stored):
    use(FakeDB({
        "DeviceTokens": [{"user_id": "u", "device_token": "phone"}],
        "BE_Preference_onboarding_details": [{"user_id": "u", "breakfast_time": stored}],
    }))

    class SixInTheMorning(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 28, 6, 0, tzinfo=tz)

    monkeypatch.setattr(reminders, "datetime", SixInTheMorning)
    with patch.object(reminders, "send_bulk_push", return_value=1) as push:
        reminders.send_meal_reminders()
    assert [c.kwargs["data"]["meal_slot"] for c in push.call_args_list] == ["breakfast"]


# -- input -------------------------------------------------------------------

@pytest.mark.parametrize("quantity", [
    pytest.param(q, marks=known("J1: eating-out quantities are not checked", raises=pytest.fail.Exception))
    for q in (-1.0, 0.0, 100000.0)
])
def test_an_impossible_eating_out_quantity_is_refused(quantity):
    with pytest.raises(ValidationError):
        OutsideFoodSwapRequest(date="2026-12-28", meal_slot="lunch", recipe_codes=["X"], quantities=[quantity])


@known("B5: the profile table has no profile_url column")
def test_saving_a_profile_picture_address_does_not_crash(use):
    use(FakeDB(
        {"BE_Basic_Details": [{"user_id": "u"}]},
        columns={"BE_Basic_Details": {"id", "created_at", "Age", "Gender", "Weight", "Hba1c",
                                      "Activity_levels", "user_id", "Height", "onboarding_id"}},
    ))
    app.dependency_overrides[get_current_user] = lambda: "u"
    try:
        response = TestClient(app, raise_server_exceptions=False).put(
            "/api/v1/user/profile", json={"profile_url": "https://example.invalid/me.jpg"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code < 500
