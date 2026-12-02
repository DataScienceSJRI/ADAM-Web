from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from routers import recipes


def client(rows, interaction=None):
    sb = MagicMock()
    tables = {}
    for name, data in (
        ("Recommendation", rows),
        ("Recipes_LU", [{"Interaction": interaction}] if interaction else []),
    ):
        q = MagicMock()
        for method in ("select", "eq", "in_", "limit", "update", "upsert", "delete"):
            getattr(q, method).return_value = q
        q.execute.return_value = SimpleNamespace(data=data)
        tables[name] = q
    sb.table.side_effect = tables.__getitem__
    return sb, tables


def plan_rows(reaction):
    return [
        {"Pkey": 1, "plan_id": "old", "Food_Name_desc": "CODE", "Reaction": "like"},
        {"Pkey": 2, "plan_id": "current", "Food_Name_desc": "CODE", "Reaction": reaction},
        {"Pkey": 3, "plan_id": "current", "Food_Name_desc": "OTHER", "Reaction": None},
    ]


@pytest.mark.parametrize("current,requested,expected", [
    (None, "L", "like"),
    ("like", "L", None),
    ("dislike", "L", "like"),
    (None, "U", "dislike"),
    ("dislike", "U", None),
    ("like", "U", "dislike"),
])
def test_plan_recipe_toggle_and_scope(current, requested, expected):
    # A global preference must not clear a currently unreacted plan entry.
    sb, tables = client(plan_rows(current), interaction=requested)
    assert recipes._set_recipe_reaction(sb, "CODE", "user", requested) == {"status": "ok"}
    q = tables["Recommendation"]
    q.update.assert_called_once_with({"Reaction": expected})
    q.in_.assert_called_once_with("Pkey", [2])
    assert q.eq.call_args_list[1].args == ("Date", date.today().isoformat())
    assert any(call.args == ("user_id", "user") for call in q.eq.call_args_list)
    assert any(call.args == ("plan_id", "current") for call in q.eq.call_args_list)
    if expected is None:
        tables["Recipes_LU"].delete.assert_called_once()
        tables["Recipes_LU"].upsert.assert_not_called()
    else:
        assert tables["Recipes_LU"].upsert.call_args.args[0]["Interaction"] == requested


def test_explicit_clear_updates_today_and_global_preference():
    sb, tables = client(plan_rows("like"), "L")
    with patch.object(recipes, "get_supabase", return_value=sb):
        assert recipes.clear_recipe_reaction("CODE", "user").status == "ok"
    tables["Recommendation"].update.assert_called_once_with({"Reaction": None})
    tables["Recommendation"].in_.assert_called_once_with("Pkey", [2])
    tables["Recipes_LU"].delete.assert_called_once()


@pytest.mark.parametrize("existing,requested", [(None, "L"), ("L", "L"), ("L", "U")])
def test_standalone_recipe_without_today_plan(existing, requested):
    sb, tables = client([], existing)
    recipes._set_recipe_reaction(sb, "CODE", "user", requested)
    tables["Recommendation"].update.assert_not_called()
    tables["Recipes_LU"].delete.assert_not_called()
    tables["Recipes_LU"].upsert.assert_called_once()


@pytest.mark.parametrize("handler,expected", [(recipes.like_recipe, "like"), (recipes.dislike_recipe, "dislike")])
def test_existing_routes_write_daily_reaction(handler, expected):
    sb, tables = client(plan_rows(None))
    with patch.object(recipes, "get_supabase", return_value=sb):
        assert handler("CODE", "user") == {"status": "ok"}
    tables["Recommendation"].update.assert_called_once_with({"Reaction": expected})
