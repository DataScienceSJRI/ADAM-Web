"""What a finished meal plan must always obey, checked on made-up dishes.

Cases marked xfail are faults known today. They are strict: once one is fixed
the test fails, and the mark should be removed.
"""
import pandas as pd
import pytest

from routers.plan import ModelOptimiser
from services.lp_optimizer import run_lp

AGE_GROUP = "Men_sedentary"
PROFILE = {"height": 170, "age": 40, "weight": 70, "gender": "Male",
           "activity_levels": "Sedentary", "age_group_col": AGE_GROUP}
DAILY_KCAL = (10 * 70 + 6.25 * 170 - 5 * 40 + 5) * 1.2
MAIN_MEALS = ("Breakfast", "Lunch", "Dinner")


def dish(code, meal, kind="Main", slot=None, gl=22.0, kcal=750.0):
    return {"Recipe_Code": code, "Recipe_Name": code, "Recipe_Category": f"{code}A", "Code_cooccurence": code,
            "Preferred_SubCategory_code": f"{code}A", "Preference_Row_ID": slot or f"{meal}-{code}",
            "Meal_Time": meal, "Dish_Type": kind, "GL": gl, "Avg_TimeAbove160_pct": 1.0, "Avg_Delta_Glucose": 1.0,
            "Energy_ENERC_Kcal": kcal, "Protein_PROTCNT_g": 30.0, "TotalFat_FATCE_g": 18.0,
            "Carbohydrate_g": kcal * 0.45 / 4, "TotalDietaryFibre_FIBTG_g": 14.0}


def menu_of_dishes():
    mains = [dish(f"{meal[0]}{n}", meal) for meal in MAIN_MEALS for n in (1, 2, 3)]
    snacks = [dish(f"N{n}", "Snacks", kind="Snacks", slot=f"sn{n}", gl=3.0, kcal=200.0) for n in (1, 2, 3)]
    return mains + snacks


def solve(dishes, ingredients=None, extra_profile=None, preferences=None):
    ear = pd.DataFrame([{"Nutrients_name": "Energy", AGE_GROUP: 2000}])
    ds = {"ear_100": ear, "tul": pd.DataFrame()}
    if preferences is not None:
        ds["preferences"] = pd.DataFrame(preferences, columns=["meal_time", "dish_type"])
    menu, summary, *_ = run_lp(
        ModelOptimiser("u"), pd.DataFrame(dishes), ds, AGE_GROUP,
        n_days=7, time_limit_sec=20, recipe_ing_df=ingredients, ear_100=ear, tul=pd.DataFrame(), profile={**PROFILE, **(extra_profile or {})},
    )
    assert summary["status"] == "Optimal", summary
    return menu


def test_every_day_has_the_three_meals_inside_the_limits():
    dishes = menu_of_dishes()
    menu = solve(dishes)
    facts = {d["Recipe_Code"]: d for d in dishes}
    for day, rows in menu.groupby("Day"):
        assert set(MAIN_MEALS) <= set(rows["Meal_Time"]), day
        kcal = sum(facts[r.Recipe_Code]["Energy_ENERC_Kcal"] * r.Serving for r in rows.itertuples())
        assert 0.9 * DAILY_KCAL - 1 <= kcal <= 1.1 * DAILY_KCAL + 1, day
        gl_by_meal = {}
        for r in rows.itertuples():
            gl_by_meal[r.Meal_Time] = gl_by_meal.get(r.Meal_Time, 0) + facts[r.Recipe_Code]["GL"] * r.Serving
        assert all(gl <= 35.01 for gl in gl_by_meal.values()), (day, gl_by_meal)
        assert sum(gl_by_meal.values()) <= 90.01, (day, gl_by_meal)
    assert menu["Day"].nunique() == 7


@pytest.mark.parametrize("meal", MAIN_MEALS)
def test_a_chosen_meal_with_no_main_left_stops_the_plan(meal):
    dishes = [d for d in menu_of_dishes() if d["Meal_Time"] != meal]
    dishes.append(dish("S", meal, kind="Optional", gl=2.0, kcal=100.0))  # a side does not make it a meal
    with pytest.raises(ValueError, match=f"No main dish is left for {meal.lower()}"):
        solve(dishes, preferences=[(m, "Main") for m in MAIN_MEALS])


def test_a_meal_with_no_main_chosen_is_not_demanded():
    dishes = [d for d in menu_of_dishes() if d["Meal_Time"] != "Lunch"]
    menu = solve(dishes, preferences=[("Breakfast", "Main"), ("Dinner", "Main"), ("Lunch", "Side")])
    assert "Lunch" not in set(menu["Meal_Time"])


def test_a_side_is_not_served_without_its_main():
    lonely = dish("Z", "Lunch", kind="Optional", slot="no-main-here", gl=0.1, kcal=300.0)
    menu = solve(menu_of_dishes() + [lonely])
    assert "Z" not in set(menu["Recipe_Code"])


@pytest.mark.parametrize("ingredient", [
    "butter, unsalted",
    "butter, without salt",
    "enriched, without added salt",
    "dry roasted, without salt added",
    "beets, canned, no salt added",
])
def test_only_salt_counts_as_salt(ingredient):
    # Two lunches that differ by a little GL, so a false salt penalty on the first flips the choice.
    dishes = [d for d in menu_of_dishes() if d["Recipe_Code"] not in ("L1", "L2", "L3")]
    dishes += [dish("L1", "Lunch", gl=20.0), dish("L9", "Lunch", gl=24.0)]
    for d in dishes[-2:]:
        d["Recipe_Category"] = "L1A"  # both the same kind of dish, so only salt tells them apart

    def lunches(name):
        ingredients = pd.DataFrame([
            {"Recipe_Code": "L1", "Ingredients": name, "Ing_raw_amounts_g": 20.0, "Food_Group": "fats"}])
        menu = solve(dishes, ingredients)
        return menu[menu["Meal_Time"] == "Lunch"]["Recipe_Code"].value_counts().to_dict()

    assert lunches(ingredient) == lunches("butter")


@pytest.mark.parametrize("ingredient", ["salt", "butter, plain, with salt added", "black salt (kala namak)"])
def test_salt_is_still_counted(ingredient):
    dishes = [d for d in menu_of_dishes() if d["Recipe_Code"] not in ("L1", "L2", "L3")]
    dishes += [dish("L1", "Lunch", gl=20.0), dish("L9", "Lunch", gl=24.0)]
    for d in dishes[-2:]:
        d["Recipe_Category"] = "L1A"

    def lunches(name):
        ingredients = pd.DataFrame([
            {"Recipe_Code": "L1", "Ingredients": name, "Ing_raw_amounts_g": 20.0, "Food_Group": "fats"}])
        menu = solve(dishes, ingredients)
        return menu[menu["Meal_Time"] == "Lunch"]["Recipe_Code"].value_counts().to_dict()

    assert lunches(ingredient) != lunches("butter")        # 20 g of it is well over the limit


def plan_for_rice_with_a_vegetable_side(tmp_path, monkeypatch):
    """Run the whole planner for someone who likes rice with a vegetable side at
    lunch and dinner. Dal is the paired second dish, the vegetable the third."""
    monkeypatch.chdir(tmp_path)  # the planner writes debug files where it runs
    kinds = {"RICE": ("A1A", "Rice"), "DAL": ("B1A", "Dal"), "VEG": ("D2A", "Vegetable")}
    recipes = pd.DataFrame([
        {"Recipe_Code": code, "Recipe_Name": code, "Recipe_Category": sub, "Carbohydrate_g": 80.0,
         "Energy_ENERC_KJ": 3000.0, "Protein_PROTCNT_g": 25.0, "TotalFat_FATCE_g": 15.0,
         "TotalDietaryFibre_FIBTG_g": 10.0}
        for code, (sub, _) in kinds.items()])
    tags = pd.DataFrame([
        {"Recipe_Code": code, "Recipe Name": code, "Code_cooccurence": sub[:2], "Subcategories": sub,
         "Breakfast": 0, "Lunch": 1, "Dinner": 1, "Snack": 0}
        for code, (sub, _) in kinds.items()])
    subcategories = pd.DataFrame(
        [{"Code": sub, "SubCategory": name, "MainCategoryCode": sub[:2]} for sub, name in kinds.values()])
    tables = {
        "recipes": recipes, "recipe_tag": tags, "subcategories": subcategories, "sub_category": subcategories,
        "sub_category_gi_gl": pd.DataFrame([{"Code": sub, "GI_Avg": 50} for sub, _ in kinds.values()]),
        "model": pd.DataFrame(
            [{"Subcategories": sub, "Delta_Glucose": 20, "TimeAbove160_pct": 5} for sub, _ in kinds.values()]),
        "main1_main2_mapping": pd.DataFrame(
            [{"Main1_Code": "A1A", "Main2_Code": "B1A", "Main3_Code": "D2A", "Optional": ""}]),
        "preferences": pd.DataFrame(
            [{"UID": "u", "meal_time": meal, "dish_type": kind, "sub_category": name}
             for meal in ("Lunch", "Dinner") for kind, name in (("Main", "Rice"), ("Side", "Vegetable"))]),
        "ear_100": pd.DataFrame([{"Nutrients_name": "Energy", AGE_GROUP: 2000}]),
        "tul": pd.DataFrame(),
    }

    class Planner(ModelOptimiser):
        def load_data(self, profile=None):
            return {name: table.copy() for name, table in tables.items()}

    out = Planner("u").run(uid="u", top_n=10, profile=PROFILE, user_preference="yes")
    choices = out["top_personalized_choices"]
    return set(zip(choices["Meal_Time"], choices["Recipe_Code"]))


@pytest.mark.parametrize("meal", [
    "Lunch",
    pytest.param("Dinner", marks=pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="P1: chosen dinner sides are dropped")),
])
def test_a_chosen_side_is_a_candidate(tmp_path, monkeypatch, meal):
    assert (meal, "VEG") in plan_for_rice_with_a_vegetable_side(tmp_path, monkeypatch)
