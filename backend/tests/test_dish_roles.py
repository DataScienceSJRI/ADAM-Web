"""Dish roles, dishes added from diet recall, and the hand-written accommodations.

All dishes here are made up.
"""
import ast
import inspect

import pandas as pd
import pytest

from models.schemas import GeneratePlanRequest
from routers import plan
from routers.plan import ModelOptimiser
from services.dish_roles import enforce_dish_roles
from tests.fake_db import FakeDB
from tests.test_planner_rules import dish, menu_of_dishes, solve


def row(code, sub, role, meal="Lunch", pref="1"):
    return {"Recipe_Code": code, "Recipe_Category": sub, "Dish_Type": role, "Meal_Time": meal,
            "Preference_Row_ID": pref}


def roles(*rows, recall=()):
    out, _ = enforce_dish_roles(pd.DataFrame(rows), recall_pairs=set(recall))
    return {(r.Recipe_Code, r.Dish_Type) for r in out.itertuples()}


# -- the roles themselves ------------------------------------------------------

def test_a_staple_is_never_a_companion():
    kept = roles(row("RICE", "E2A", "Main"), row("DAL", "B1A", "Main 2"), row("CHAPATHI", "C1A", "Optional"))
    assert kept == {("RICE", "Main"), ("DAL", "Main 2")}


def test_a_salad_does_not_take_the_main_slot_from_a_staple():
    kept = roles(row("RICE", "E2A", "Main"), row("DAL", "B1A", "Main 2"),
                 row("SALAD", "G2A", "Main", pref="2"), row("CHUTNEY", "F1A", "Main 2", pref="2"))
    assert ("SALAD", "Main") not in kept and ("RICE", "Main") in kept


def test_a_meal_with_no_staple_keeps_its_main():
    assert ("SPROUTS", "Main") in roles(row("SPROUTS", "G2A", "Main", meal="Breakfast"))


def test_papad_never_takes_the_gravy_slot():
    assert roles(row("RICE", "E2A", "Main"), row("PAPAD", "H1C", "Main 2")) == {
        ("RICE", "Main"), ("PAPAD", "Optional")}


def test_a_bare_staple_goes_only_if_it_was_never_eaten_bare():
    rows = (row("RICE", "E2A", "Main"), row("DAL", "B1A", "Main 2"), row("LEMON", "E1A", "Main", pref="2"))
    assert ("LEMON", "Main") not in roles(*rows)
    assert ("LEMON", "Main") in roles(*rows, recall=[("Lunch", "LEMON")])


# -- second and third dishes from diet recall ----------------------------------

def inject(recall_codes):
    """Someone plans rice and dal at lunch, and has logged other dishes with the rice."""
    subcategory = {"RICE": "E2A", "DAL": "B1A", "GOURD": "D1A", "PORIYAL": "D2A", "CHAPATHI": "C1A"}
    scored = pd.DataFrame([{"Recipe_Code": c, "Recipe_Category": s} for c, s in subcategory.items()])
    top = pd.DataFrame([
        {**row("RICE", "E2A", "Main"), "Preferred_SubCategory_code": "E2A", "Preference_Row_ID": 1},
        {**row("DAL", "B1A", "Main 2"), "Preferred_SubCategory_code": "B1A", "Preference_Row_ID": 1},
    ])
    ds = {
        "main1_main2_mapping": pd.DataFrame(
            [{"Main1_Code": "E2A", "Main2_Code": "B1A, D1A", "Main3_Code": "D2A", "Optional": ""}]),
        "liked_recipe_codes": set(recall_codes),
        "dietrecall_logged_pairs": {("Lunch", c) for c in recall_codes},
    }
    return ModelOptimiser("")._inject_liked_recipes(top, scored, ds)


def test_recall_dishes_join_the_meal_of_their_main():
    out = inject({"GOURD", "PORIYAL"})
    added = {(r.Recipe_Code, r.Dish_Type, r.Preference_Row_ID) for r in out.itertuples()}
    assert {("GOURD", "Main 2", 1), ("PORIYAL", "Main 3", 1)} <= added
    mains = set(out.loc[out["Dish_Type"] == "Main", "Preference_Row_ID"])
    assert set(out["Preference_Row_ID"]) <= mains      # nothing sits in a group with no main


def test_a_staple_from_recall_gets_a_meal_of_its_own():
    out = inject({"CHAPATHI"})
    assert set(out.loc[out["Recipe_Code"] == "CHAPATHI", "Dish_Type"]) == {"Main"}


def realistic(meals):
    """Give each made-up dish carbohydrate, protein and fat in step with its
    energy (45%, 18%, 30%), so that adding side dishes stays inside the
    planner's daily and weekly ranges."""
    return [{**d, "Carbohydrate_g": d["Energy_ENERC_Kcal"] * 0.45 / 4,
             "Protein_PROTCNT_g": d["Energy_ENERC_Kcal"] * 0.18 / 4,
             "TotalFat_FATCE_g": d["Energy_ENERC_Kcal"] * 0.30 / 9} for d in meals]


def test_the_solver_serves_the_recall_second_and_third_dish():
    out = inject({"GOURD", "PORIYAL"})
    meals = [{**d, "Energy_ENERC_Kcal": 500.0} if d["Meal_Time"] != "Snacks" else d
             for d in menu_of_dishes() if d["Meal_Time"] != "Lunch"]
    facts = {"RICE": (22.0, 600.0), "DAL": (8.0, 200.0), "GOURD": (8.0, 200.0), "PORIYAL": (0.1, 300.0)}
    for r in out.itertuples():
        gl, kcal = facts[r.Recipe_Code]
        meals.append({**dish(r.Recipe_Code, "Lunch", kind=r.Dish_Type, slot="1", kcal=kcal, gl=gl),
                      "Recipe_Category": r.Recipe_Category})
    for code, sub in (("SAMBAR", "B1B"), ("KOOTU", "B1C")):     # enough second dishes to vary the week
        meals.append({**dish(code, "Lunch", kind="Main 2", slot="1", kcal=200.0, gl=9.0), "Recipe_Category": sub})
    lunch = solve(realistic(meals)).query("Meal_Time == 'Lunch'")
    assert {"GOURD", "PORIYAL"} <= set(lunch["Recipe_Code"])
    for _, day in lunch.groupby("Day"):
        assert "RICE" in set(day["Recipe_Code"])               # no second or third dish on its own


# -- hand-written accommodations -----------------------------------------------

def overrides():
    """USER_OVERRIDES as written in routers/plan.py, so no id is repeated here."""
    for node in ast.walk(ast.parse(inspect.getsource(plan))):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "USER_OVERRIDES":
            return ast.literal_eval(node.value)
    raise AssertionError("USER_OVERRIDES is no longer in routers/plan.py")


def test_the_accommodations_are_all_still_there():
    flags = {name for entry in overrides().values() for name in entry}
    assert flags >= {
        "_egg_every_day_hard", "_boiled_egg_daily_hard", "_nonveg_main2_only_hard", "_egg_every_day_breakfast_hard",
        "_protein_g_per_kg_min", "_protein_g_per_kg_max", "_user_per_meal_gl_cap_override",
        "_user_per_day_gl_cap_override",
    }


@pytest.mark.parametrize("index", range(len(overrides())))
def test_each_accommodation_reaches_the_optimiser(use_db, tmp_path, monkeypatch, index):
    user, wanted = list(overrides().items())[index]
    monkeypatch.chdir(tmp_path)
    use_db(FakeDB({"BE_Onboarding_Sessions": [{"onboarding_id": "o", "plan_status": "generating"}]}))
    seen = []
    monkeypatch.setattr(ModelOptimiser, "run", lambda self, **kwargs: seen.append(dict(kwargs["profile"])) or {})
    plan._run_plan_background(user, GeneratePlanRequest(onboarding_id="o", week_no=1),
                              {"age_group_col": "Men_sedentary", "diet_type": "non-veg"})
    assert seen, "the planner never ran"
    for attempt in seen:                               # retries must keep them too
        assert wanted.items() <= attempt.items()


def egg_breakfast(boiled_name="Boiled egg"):
    """Seven breakfast staples, each with a chutney or an egg beside it. The
    chutney is lighter, so only an accommodation puts egg on every day."""
    meals = [d for d in menu_of_dishes() if d["Meal_Time"] != "Breakfast"]
    for n, letter in enumerate("ABCDEFG", start=1):
        group = str(n)
        meals.append({**dish(f"TIFFIN{n}", "Breakfast", slot=group, gl=22.0, kcal=450.0),
                      "Recipe_Category": f"A1{letter}"})
        for code, sub, name, egg, gl in ((f"CHUTNEY{n}", "F1A", f"Chutney {n}", 0, 2.0),
                                         (f"EGG{n}", "G2T", f"Egg dish {n}", 1, 6.0),
                                         ("BOILED", "G2T", boiled_name, 1, 7.0)):
            meals.append({**dish(code, "Breakfast", kind="Main 2", slot=group, gl=gl, kcal=250.0),
                          "Recipe_Category": sub, "Recipe_Name": name,
                          "Vegetarian": 1 - egg, "Ovo-vegetarian": egg})
    return realistic(meals)


def egg_days(boiled_name="Boiled egg", **flags):
    menu = solve(egg_breakfast(boiled_name), extra_profile={"non_veg_types": ["Egg"], **flags})
    return menu[menu["Recipe_Code"].str.startswith("EGG") | (menu["Recipe_Code"] == "BOILED")]


def test_without_an_accommodation_egg_is_not_served_every_day():
    assert egg_days()["Day"].nunique() < 7


@pytest.mark.parametrize("flag", ["_egg_every_day_hard", "_egg_every_day_breakfast_hard"])
def test_an_egg_accommodation_still_puts_egg_on_every_day(flag):
    assert set(egg_days(**{flag: True})["Day"]) == set(range(1, 8))


@pytest.mark.parametrize("name", ["Boiled egg", "Boiled egg (variant 1)", "Boiled egg (variant 2)"])
def test_a_boiled_egg_accommodation_still_serves_that_dish_every_day(name):
    served = egg_days(boiled_name=name, _boiled_egg_daily_hard=True)
    assert set(served.loc[served["Recipe_Code"] == "BOILED", "Day"]) == set(range(1, 8))


@pytest.mark.parametrize("name", ["Boiled egg curry", "Egg, boiled (variant 1)"])
def test_the_boiled_egg_accommodation_is_for_that_dish_only(name):
    served = egg_days(boiled_name=name, _boiled_egg_daily_hard=True)
    assert served.loc[served["Recipe_Code"] == "BOILED", "Day"].nunique() < 7
