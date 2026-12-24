"""/api/v2: the calorie rules and the server banner."""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from core.auth import get_current_user
from main import app
from routers import v2_app


@pytest.fixture(autouse=True)
def _auth():
    app.dependency_overrides[get_current_user] = lambda: "user@test.com"
    yield
    app.dependency_overrides.clear()


def _tables(data: dict):
    sb, mocks = MagicMock(), {}

    def table(name):
        if name not in mocks:
            tm = MagicMock()
            for method in ("select", "eq", "is_", "in_", "order", "limit", "gte", "lte", "range", "insert", "update"):
                getattr(tm, method).return_value = tm
            tm.execute.return_value = MagicMock(data=data.get(name, []))
            mocks[name] = tm
        return mocks[name]

    sb.table.side_effect = table
    sb._tables = mocks
    return sb


def test_full_portion_energy_and_missing_data_is_null():
    sb = _tables({
        "Recipe": [{"Recipe_Code": "A", "Energy_ENERC_KJ": 418.4}, {"Recipe_Code": "B", "Energy_ENERC_KJ": None}],
        "RecipeTagging": [{"Recipe_Code": "A", "Portion": 2.0, "Description": "piece", "Portion weight (g)": "nan"}],
    })
    facts = v2_app.recipe_facts(sb, ["A", "B"])
    assert facts["A"]["energy_kcal"] == pytest.approx(100)
    assert facts["A"]["portion_weight_g"] is None
    assert facts["B"]["energy_kcal"] is None and facts["B"]["unit"] is None
    assert v2_app._kcal_for_amount(facts, "A", 4) == pytest.approx(200)  # 4 pieces, portion of 2
    assert v2_app._kcal_for_amount(facts, "B", 1) is None


def test_quantity_is_the_proportion_without_a_portion():
    facts = {"A": {"energy_kcal": 100.0, "portion": None}}
    assert v2_app._kcal_for_amount(facts, "A", 1.5) == 150.0


def test_meta_needs_no_sign_in(monkeypatch):
    app.dependency_overrides.clear()
    monkeypatch.setenv("ADAM_ENVIRONMENT", "test")
    body = TestClient(app).get("/api/v2/meta").json()
    assert body["environment"] == "test"
