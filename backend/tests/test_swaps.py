"""Swaps a participant asks for: portions, refusals, alternatives and saving."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from models.schemas import MealSlot
from services import replacement as service
from services.swap_rules import (
    Budget, Dish, amount_text, choose_portions, over_budget_message, quantities_for,
)


class _Query:
    def __init__(self, db, name):
        self.db, self.name = db, name
        self.filters, self.action, self.payload = [], "select", None
        self.window = None

    def _where(self, test):
        self.filters.append(test)
        return self

    def select(self, *_):
        return self

    def eq(self, col, value):
        return self._where(lambda r: r.get(col) == value)

    def neq(self, col, value):
        return self._where(lambda r: r.get(col) != value)

    def in_(self, col, values):
        values = list(values)
        return self._where(lambda r: r.get(col) in values)

    def order(self, *_, **__):
        return self

    def limit(self, _):
        return self

    def range(self, first, last):
        self.window = (first, last + 1)
        return self

    def insert(self, rows):
        self.action, self.payload = "insert", rows
        return self

    def delete(self):
        self.action = "delete"
        return self

    def update(self, values):
        self.action, self.payload = "update", values
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.name, [])
        if (self.name, self.action) in self.db.failing:
            raise RuntimeError("database refused")
        if self.action == "insert":
            added = []
            for row in self.payload:
                self.db.last_pkey += 1
                added.append({**row, "Pkey": self.db.last_pkey})
            rows.extend(added)
            return SimpleNamespace(data=added)
        found = [r for r in rows if all(test(r) for test in self.filters)]
        if self.action == "delete":
            self.db.tables[self.name] = [r for r in rows if r not in found]
        elif self.action == "update":
            for row in found:
                row.update(self.payload)
        if self.window:
            found = found[slice(*self.window)]
        return SimpleNamespace(data=[dict(r) for r in found])


class _DB:
    def __init__(self, tables):
        self.tables, self.failing, self.last_pkey = tables, set(), 1000

    def table(self, name):
        return _Query(self, name)


# code: (name, category, unit, portion, carbs, kcal, vegetarian)
_FOODS = {
    "DOSA": ("Dosa", "CARB", "Number", 2, 40, 200, 1),
    "IDLI": ("Idli", "CARB", "Number", 2, 30, 190, 1),
    "RICE": ("Rice", "CARB", "Cup", 1, 56, 270, 1),
    "DAL": ("Dal", "SIDE", "Cup", 1, 10, 150, 1),
    "PANEER": ("Paneer curry", "SIDE", "Cup", 1, 8, 300, 1),
    "CHICKEN": ("Chicken curry", "MEAT", "Cup", 1, 6, 350, 0),
    "SALAD": ("Salad", "GREENS", "Cup", 1, 2, 140, 1),
}


def env_eligible():
    return {c for c, f in _FOODS.items() if f[6]}


def _db(planned=(("DOSA", 2.0), ("DAL", 1.0))):
    return _DB({
        "Recipe": [
            {"Recipe_Code": code, "Recipe_Name": f[0], "Recipe_Category": f[1], "Carbohydrate_g": f[4],
             "TotalDietaryFibre_FIBTG_g": 0, "Energy_ENERC_KJ": f[5] * 4.184}
            for code, f in _FOODS.items()
        ],
        "RecipeTagging": [
            {"Recipe_Code": code, "Description": f[2], "Portion": f[3], "Portion weight (g)": 100}
            for code, f in _FOODS.items()
        ],
        "SubCategory_foods_GI_GL": [{"Code": c, "GI_Avg": 50} for c in ("CARB", "SIDE", "MEAT", "GREENS")],
        "Recommendation": [
            {"Pkey": i, "user_id": "u", "Date": "2026-12-24", "Timings": "Dinner", "plan_id": "p",
             "WeekNo": 1, "onboarding_id": "o", "Food_Name_desc": code, "Food_Qty": qty,
             "is_outside_food": False}
            for i, (code, qty) in enumerate(planned, 1)
        ],
        "FinalSummary": [
            {"Pkey": 100 + i, "user_id": "u", "plan_id": "p", "Date": "2026-12-24", "Meal_Time": "Dinner",
             "Recipe_Code": code}
            for i, (code, _) in enumerate(planned)
        ],
    })


@pytest.fixture
def env():
    db = _db()
    allergens: set[str] = set()
    with (
        patch.object(service, "get_supabase", return_value=db),
        patch.object(service, "build_profile", return_value={"diet_type": "veg"}),
        patch.object(service, "_fetch_diet_allowed_codes",
                     return_value={c for c, f in _FOODS.items() if f[6]}),
        patch.object(service, "_fetch_allergen_codes", return_value=allergens),
        patch.object(service, "_fetch_eligible_codes",
                     side_effect=lambda *_: env_eligible() - allergens),
    ):
        yield SimpleNamespace(db=db, allergens=allergens)


def ask(codes, originals=None, call=None):
    return (call or service.request_swap)("u", "2026-12-24", MealSlot.DINNER, codes, originals)


def meal(db):
    return {r["Food_Name_desc"]: r["Food_Qty"] for r in db.tables["Recommendation"]}


def _dish(**kw):
    return Dish(**{"code": "X", "name": "Rice", "category": "C", "unit": "Cup", "portion": 1.0,
                   "gl": 10.0, "kcal": 100.0, **kw})


def test_portions_are_the_closest_to_the_budget_not_the_smallest():
    assert choose_portions([_dish()], Budget(gl=15, kcal=150)) == [1.5]
    assert choose_portions([_dish()], Budget(gl=10, kcal=100)) == [1.0]


def test_either_limit_can_rule_a_swap_out():
    assert choose_portions([_dish(gl=0, kcal=400)], Budget(gl=10, kcal=100)) is None
    assert choose_portions([_dish(gl=30, kcal=10)], Budget(gl=10, kcal=100)) is None


@pytest.mark.parametrize("unit,portion,amounts", [
    ("Cup", 1, [0.5, 1.0, 1.5, 2.0]),
    ("Cup", 0.5, [0.5, 1.0]),          # half a portion would be a quarter cup
    ("Cup", 0.1, [0.5]),
    ("Number", 2, [1.0, 2.0, 3.0, 4.0]),
    ("Cup", 1.5, [1.0, 1.5, 2.0, 3.0]),
    ("Tablespoon", 1, [1.0, 2.0]),     # no half spoons
    ("Cup", None, [0.5, 1.0, 1.5, 2.0]),
])
def test_a_swap_only_gives_amounts_the_planner_would(unit, portion, amounts):
    dish = _dish(unit=unit, portion=portion)
    assert [dish.amount(q) for q in quantities_for(dish)] == amounts


def test_nothing_under_half_a_unit_is_chosen_or_named_in_a_refusal():
    dish = _dish(portion=0.5, gl=10, kcal=100)          # a portion is half a cup
    assert choose_portions([dish], Budget(gl=5, kcal=50)) is None
    assert over_budget_message([dish], Budget(gl=5, kcal=50)).startswith(
        "Even the smallest portion, 0.5 cup of Rice,"
    )


def test_amounts_read_in_the_recipes_own_units():
    assert amount_text(_dish(), 0.5) == "0.5 cup of Rice"
    assert amount_text(_dish(), 1.5) == "1.5 cups of Rice"
    assert amount_text(_dish(name="Idli", unit="Number", portion=2), 1.0) == "2 pieces of Idli"
    assert amount_text(_dish(name="Idli", unit="number"), 1.0) == "1 piece of Idli"
    assert amount_text(_dish(name="Dosa", unit="Medium"), 2) == "2 medium servings of Dosa"
    assert amount_text(_dish(name="Dosa", unit="Regular"), 1) == "1 regular serving of Dosa"
    assert amount_text(_dish(unit="Glass", name="Milk"), 2) == "2 glasses of Milk"


def test_a_swap_that_fits_is_saved_with_absolute_amounts(env):
    result = ask(["IDLI"], ["DOSA"])
    assert result.possible and result.reason is None
    # Dosa (GL 20, 200 kcal): idli at a whole portion is nearest, and is 2 idli.
    assert [(i.recipe_code, i.quantity, i.unit) for i in result.combination] == [("IDLI", 2.0, "Number")]
    assert meal(env.db) == {"DAL": 1.0, "IDLI": 2.0}
    assert sorted(r["Recipe_Code"] for r in env.db.tables["FinalSummary"]) == ["DAL", "IDLI"]
    assert {r["Meal_GL"] for r in env.db.tables["FinalSummary"]} == {20.0}


def test_v1_still_answers_in_proportions(env):
    result = ask(["IDLI"], ["DOSA"], call=service.request_on_demand_replacement)
    assert result.model_dump(exclude_none=True) == {"possible": True, "combination": [
        {"recipe_code": "IDLI", "recipe_name": "Idli", "quantity": 1.0, "unit": "Number", "gl": 15.0},
    ]}


def test_too_much_is_explained_and_alternatives_can_be_made(env):
    result = ask(["RICE", "PANEER"], ["DOSA"])
    assert not result.possible and result.reason == "over_budget"
    assert result.message == (
        "Even the smallest portions, 0.5 cup of Rice and 0.5 cup of Paneer curry, will still "
        "exceed your calorie budget for this meal."
    )
    assert meal(env.db) == {"DOSA": 2.0, "DAL": 1.0}  # untouched
    assert result.alternatives
    for option in result.alternatives:
        codes = [i.recipe_code for i in option.items]
        env.db.tables = _db().tables
        made = ask(codes, ["DOSA"])
        assert made.possible, option.text
        assert [(i.recipe_code, i.quantity) for i in made.combination] == [
            (i.recipe_code, i.quantity) for i in option.items
        ]


def test_a_vegetarian_cannot_ask_for_chicken(env):
    result = ask(["CHICKEN"], ["DAL"])
    assert result.reason == "diet"
    assert result.message == "Chicken curry is not vegetarian. Your diet is set to vegetarian."
    assert result.alternatives
    assert all(i.recipe_code != "CHICKEN" for o in result.alternatives for i in o.items)
    assert meal(env.db) == {"DOSA": 2.0, "DAL": 1.0}
    assert ask(["CHICKEN"], ["DAL"], call=service.request_on_demand_replacement).possible is False


def test_an_allergen_is_refused_and_never_offered(env):
    env.allergens.add("IDLI")
    result = ask(["IDLI"], ["DOSA"])
    assert result.reason == "allergy"
    assert result.message == "Idli contains something you are allergic to."
    assert all(i.recipe_code != "IDLI" for o in result.alternatives for i in o.items)


@pytest.mark.parametrize("codes,originals,reason", [
    (["NOPE"], ["DOSA"], "unknown_dish"),
    (["IDLI"], ["RICE"], "original_not_found"),
    (["DAL"], ["DOSA"], "already_in_meal"),
])
def test_other_refusals_change_nothing(env, codes, originals, reason):
    result = ask(codes, originals)
    assert result.reason == reason and result.message
    assert meal(env.db) == {"DOSA": 2.0, "DAL": 1.0}


def test_no_planned_meal_writes_nothing(env):
    env.db.tables["Recommendation"] = []
    with patch.object(service, "_fetch_slot_gl", return_value=(0.0, [])):
        assert ask(["IDLI"]).reason == "no_meal"
    assert env.db.tables["Recommendation"] == []


def test_a_refused_insert_keeps_the_meal_and_says_so(env):
    env.db.failing.add(("Recommendation", "insert"))
    result = ask(["IDLI"], ["DOSA"])
    assert result.possible is False and result.reason == "save_failed"
    assert result.message and meal(env.db) == {"DOSA": 2.0, "DAL": 1.0}


def test_a_refused_delete_takes_the_new_rows_back_out(env):
    execute, deletes = _Query.execute, []

    def refuse_the_first_delete(query):
        if (query.name, query.action) == ("Recommendation", "delete"):
            deletes.append(query)
            if len(deletes) == 1:
                raise RuntimeError("database refused")
        return execute(query)

    with patch.object(_Query, "execute", refuse_the_first_delete):
        result = ask(["IDLI"], ["DOSA"])
    assert result.reason == "save_failed"
    assert meal(env.db) == {"DOSA": 2.0, "DAL": 1.0}


def test_ready_options_are_ones_the_request_accepts(env):
    with patch.object(service, "_fetch_companion_subcategories", return_value=set()):
        offered = service.get_preapproved_replacements("2026-12-24", 1, MealSlot.DINNER, ["DOSA"], "u")
    assert offered.same_category
    for combo in offered.same_category:
        env.db.tables = _db().tables
        made = ask([i.recipe_code for i in combo], ["DOSA"])
        assert made.possible
        assert [(i.recipe_code, i.quantity) for i in made.combination] == [
            (i.recipe_code, i.quantity) for i in combo
        ]


def test_an_offer_for_two_dishes_is_sized_like_the_request_that_saves_it(env):
    # Nothing can stand in for the dal, but taking the offer still removes it.
    with (
        patch.object(service, "_fetch_companion_subcategories", return_value=set()),
        patch.object(service, "_fetch_eligible_codes", return_value={"IDLI"}),
    ):
        offered = service.get_preapproved_replacements(
            "2026-12-24", 1, MealSlot.DINNER, ["DOSA", "DAL"], "u")
    assert offered.same_category
    card = [(i.recipe_code, i.quantity) for i in offered.same_category[0]]
    made = ask(["IDLI"], ["DOSA", "DAL"])
    assert [(i.recipe_code, i.quantity) for i in made.combination] == card
    assert meal(env.db) == dict(card)


def test_a_meal_far_smaller_than_the_planned_one_is_not_suggested(env):
    env.db.tables = _db(planned=(("RICE", 1.0), ("DAL", 1.0))).tables   # 420 kcal
    result = ask(["CHICKEN", "PANEER"], ["RICE", "DAL"])
    assert result.reason == "diet" and result.alternatives
    assert all(o.energy_kcal >= 0.6 * 420 for o in result.alternatives)


def test_any_dish_that_fits_is_offered_when_nothing_of_the_same_kind_does(env):
    # Nothing else is a SIDE, so a swap asked for in place of dal has no like dish.
    with patch.object(service, "_fetch_eligible_codes", return_value={"IDLI", "DOSA", "SALAD"}):
        result = ask(["RICE"], ["DAL"])
    assert result.reason == "over_budget"
    assert [o.text for o in result.alternatives] == ["1 cup of Salad"]
