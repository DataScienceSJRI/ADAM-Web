"""The light daily summary and the change check the app keeps its data with."""

from datetime import date, timedelta
from unittest.mock import patch

import pandas as pd
import pytest

from routers import kpi, v2_app
from tests.test_swaps import _DB, _Query


class _Ranged(_Query):
    def gte(self, col, value):
        return self._where(lambda r: r.get(col) >= value)

    def lte(self, col, value):
        return self._where(lambda r: r.get(col) <= value)

    def lt(self, col, value):
        return self._where(lambda r: r.get(col) < value)


class _Database(_DB):
    def table(self, name):
        return _Ranged(self, name)


TODAY = date.today()


def day(n: int) -> str:
    return str(TODAY + timedelta(days=n))


def _log(row_id, when, slot, gl, kcal, code="IDLI", qty=2.0):
    return {"ID": row_id, "user_id": "u", "Date": day(when), "meal_slot": slot, "GL": gl,
            "Energy_Kcal": kcal, "Food_Name_desc": code, "Food_Qty": qty, "Food_Name": "Idli"}


@pytest.fixture
def db():
    plan = [
        {"Pkey": n, "user_id": "u", "Date": day(n - 3), "Timings": "Lunch", "plan_id": "p",
         "Food_Name_desc": "IDLI", "Food_Qty": 2.0, "Energy_kcal": 200}
        for n in range(1, 6)
    ]
    database = _Database({
        "Recommendation": plan,
        "RecommendationsBackup": [dict(r) for r in plan],
        "FinalSummary": [{"user_id": "u", "plan_id": "p", "Date": day(0), "Meal_Time": "Lunch",
                          "Recipe_Code": "IDLI", "GL": 15.0, "Optimal_proportion": 1.0}],
        "DietRecall": [
            _log("a", 0, "lunch", 12.0, 180),
            _log("b", -1, "lunch", 30.0, 400),
            _log("c", -2, "lunch", 10.0, 200),
            _log("d", -5, "dinner", 22.0, 500),
        ],
        "Recipe": [{"Recipe_Code": "IDLI", "Recipe_Category": "CARB", "Carbohydrate_g": 30,
                    "TotalDietaryFibre_FIBTG_g": 0, "Energy_ENERC_KJ": 800, "Protein_PROTCNT_g": 6,
                    "TotalFat_FATCE_g": 1}],
        "RecipeTagging": [{"Recipe_Code": "IDLI", "Portion": 2}],
        "SubCategory_foods_GI_GL": [{"Code": "CARB", "GI_Avg": 50}],
        "user_weight_log": [{"user_id": "u", "weight_kg": 71.5, "date": day(-4)}],
        "PhotoMeal": [], "MealImageReview": [], "BE_Basic_Details": [],
    })
    profile = {"height": 170, "age": 40, "weight": 70, "gender": "male",
               "activity_levels": "Sedentary", "age_group_col": "AG"}
    ear = pd.DataFrame([{"Nutrients_name": "Protein", "AG": 54}])
    with (
        patch.object(kpi, "get_supabase", return_value=database),
        patch.object(v2_app, "get_supabase", return_value=database),
        patch.object(kpi, "build_profile", return_value=profile),
        patch.object(kpi, "_fetch_cached", return_value=ear),
        patch.object(kpi.photo_meals, "get_supabase", return_value=database),
    ):
        yield database


@pytest.mark.parametrize("when", [0, -1])
def test_the_light_summary_has_the_same_numbers_as_v1(db, when):
    full = kpi.get_kpi(plan_date=day(when), user_id="u")
    light = v2_app.get_kpi_light(plan_date=date.fromisoformat(day(when)), user_id="u")
    for field in ("date", "nutrient_summary", "gl_by_meal", "latest_weight"):
        assert light[field] == full[field], field
    assert light["days_logged"] == v2_app.get_logging_days(days=14, user_id="u")["days_logged"] == 3
    assert set(light) == {"date", "nutrient_summary", "gl_by_meal", "latest_weight", "days_logged"}
    # The figures are real ones, not two empty answers agreeing.
    assert full["gl_by_meal"]["lunch"]["weighted_avg_past_14d"]
    assert any(n["Intake"] for n in full["nutrient_summary"])


def check():
    return v2_app.get_changes(today=TODAY, user_id="u")


def test_the_change_check_names_the_plan_for_each_coming_day(db):
    plans = check()["plans"]
    assert list(plans) == [day(n) for n in range(14)]
    assert plans[day(0)] == "p" and plans[day(9)] is None
    db.tables["Recommendation"].append(
        {"Pkey": 99, "user_id": "u", "Date": day(1), "plan_id": "new", "Food_Name_desc": "IDLI"}
    )
    assert check()["plans"][day(1)] == "new"


@pytest.mark.parametrize("change", ["edit", "remove", "review", "staff_match"])
def test_the_change_check_moves_only_for_the_day_that_changed(db, change):
    db.tables["PhotoMeal"].append({"recall_id": "b", "user_id": "u", "match_status": "pending"})
    before = check()["log"]
    assert list(before) == [day(n) for n in range(-13, 1)]
    assert check()["log"] == before
    if change == "edit":
        db.tables["DietRecall"][1]["Food_Qty"] = 1.0
    elif change == "remove":
        del db.tables["DietRecall"][1]
    elif change == "review":
        db.tables["MealImageReview"].append({"diet_recall_id": "b", "review_status": "approved"})
    else:
        db.tables["PhotoMeal"][0]["match_status"] = "verified"
    after = check()["log"]
    assert [d for d in before if before[d] != after[d]] == [day(-1)]
