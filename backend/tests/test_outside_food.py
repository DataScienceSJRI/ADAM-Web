from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from models.schemas import MealSlot
from services import outside_food as service


def test_count_distinct_dated_meals_including_legacy_groups():
    rows = [
        {"id": 1, "meal_date": "2026-11-30", "meal_slot": "breakfast", "swap_group_id": "a"},
        {"id": 2, "meal_date": "2026-11-30", "meal_slot": "Breakfast", "swap_group_id": "b"},
        {"id": 3, "meal_date": "2026-11-30", "meal_slot": "lunch"},
        {"id": 4, "swap_group_id": "legacy-a"},
        {"id": 5, "swap_group_id": "legacy-a"},
    ]
    with patch("core.supabase.fetch_all_rows", return_value=rows):
        assert service._week_outside_count(MagicMock(), "user", "2026-11-30") == 3


@pytest.fixture
def swap_env():
    tables = {}
    data = {
        "cuisine_dishes": [{"recipe_code": "OUT", "recipe_name": "Curry"}],
        "Recipe": [{"Recipe_Code": "OUT", "Recipe_Name": "Curry"}],
    }
    for name in ("cuisine_dishes", "Recipe", "RecipeTagging", "Recommendation", "FinalSummary", "OutsideFoodLog"):
        query = MagicMock()
        for method in ("select", "eq", "in_", "insert", "delete", "update"):
            getattr(query, method).return_value = query
        query.execute.return_value = SimpleNamespace(data=data.get(name, []))
        tables[name] = query
    sb = MagicMock()
    sb.table.side_effect = tables.__getitem__
    slots = [
        {"Pkey": 1, "Food_Name_desc": "MAIN", "plan_id": "plan", "WeekNo": 1, "is_outside_food": False},
        {"Pkey": 2, "Food_Name_desc": "SIDE", "plan_id": "plan", "WeekNo": 1, "is_outside_food": False},
        {"Pkey": 3, "Food_Name_desc": "OUT", "plan_id": "plan", "WeekNo": 1, "is_outside_food": True},
    ]
    with (
        patch.object(service, "get_supabase", return_value=sb),
        patch.object(service, "build_profile", return_value={"diet_type": "veg"}),
        patch.object(service, "_fetch_diet_allowed_codes", return_value={"OUT"}),
        patch.object(service, "_current_plan_week", return_value={"start_date": "2026-11-30", "end_date": "2026-12-06"}),
        patch.object(service, "_week_outside_meals", return_value=set()) as meals,
        patch.object(service, "_fetch_portion_map", return_value={}),
        patch.object(service, "_compute_gl_map", return_value={}),
        patch.object(service, "_fetch_slot_gl", return_value=(0, slots)),
        patch("services.notify.notify"),
    ):
        yield tables, meals


def swap(original=None):
    return service.swap_to_outside_food(
        "user", "2026-11-30", MealSlot.BREAKFAST, ["OUT"], [1.0], original
    )


def test_only_selected_recipe_is_replaced(swap_env):
    tables, _ = swap_env
    result = swap(["MAIN"])
    assert result.possible and result.week_count == 1
    tables["Recommendation"].in_.assert_called_once_with("Pkey", [1])
    tables["FinalSummary"].in_.assert_called_once_with("Recipe_Code", ["MAIN"])


@pytest.mark.parametrize("original", [None, []])
def test_default_replaces_planned_dishes_and_preserves_outside_dishes(swap_env, original):
    tables, _ = swap_env
    assert swap(original).possible
    tables["Recommendation"].in_.assert_called_once_with("Pkey", [1, 2])
    assert set(tables["FinalSummary"].in_.call_args.args[1]) == {"MAIN", "SIDE"}


def test_dual_purpose_dish_is_still_replaced(swap_env):
    """A planned dish whose code also happens to be a valid outside-food
    catalog entry (dual-purpose: home-cooked AND orderable) must still be
    replaced like any other planned dish -- it's only "already outside food"
    if THIS row was actually stamped is_outside_food, not merely because its
    code appears in cuisine_dishes."""
    tables, _ = swap_env
    with patch.object(service, "_fetch_slot_gl", return_value=(0, [
        {"Pkey": 9, "Food_Name_desc": "OUT", "plan_id": "plan", "WeekNo": 1, "is_outside_food": False},
    ])):
        result = swap()
    assert result.possible
    tables["Recommendation"].in_.assert_called_once_with("Pkey", [9])


def test_later_addition_preserves_existing_outside_only_meal(swap_env):
    tables, meals = swap_env
    meals.return_value = {("2026-11-30", "breakfast")}
    with patch.object(service, "_fetch_slot_gl", return_value=(0, [
        {"Pkey": 3, "Food_Name_desc": "OUT", "plan_id": "plan", "WeekNo": 1, "is_outside_food": True}
    ])):
        result = swap()
    assert result.possible and result.week_count == 1
    tables["Recommendation"].delete.assert_not_called()
    tables["FinalSummary"].delete.assert_not_called()


def test_existing_meal_allowed_at_weekly_limit(swap_env):
    tables, meals = swap_env
    meals.return_value = {("2026-11-30", "breakfast")} | {
        (f"2026-12-0{i}", "lunch") for i in range(1, 5)
    }
    result = swap()
    assert result.possible and result.week_count == 5
    assert tables["OutsideFoodLog"].insert.call_args.args[0][0]["week_count"] == 5


def test_later_addition_does_not_increment_count(swap_env):
    _, meals = swap_env
    meals.return_value = {("2026-11-30", "breakfast")}
    result = swap(["SIDE"])
    assert result.possible and result.week_count == 1


def test_new_meal_blocked_at_weekly_limit(swap_env):
    tables, meals = swap_env
    meals.return_value = {(f"2026-12-0{i}", "lunch") for i in range(1, 6)}
    result = swap()
    assert not result.possible and result.reason == "weekly_limit_reached"
    tables["Recommendation"].insert.assert_not_called()
    tables["Recommendation"].delete.assert_not_called()


def test_missing_original_rejected_without_writes(swap_env):
    tables, _ = swap_env
    result = swap(["MISSING"])
    assert not result.possible and result.reason == "original_recipe_not_found"
    tables["Recommendation"].insert.assert_not_called()
    tables["Recommendation"].delete.assert_not_called()
