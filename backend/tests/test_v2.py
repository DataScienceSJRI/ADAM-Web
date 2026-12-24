"""/api/v2: the calorie rules, and that v1 and v2 photo upload write the same rows."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from core.auth import get_current_user
from main import app
from models.schemas import MealSlot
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


def _written(module_name: str, function, sb, **images):
    """Every insert and update, with generated ids and times masked."""
    with patch(f"{module_name}.get_supabase", return_value=sb):
        function(user_id="u", plan_id="p", meal_slot=MealSlot.LUNCH, date="2026-01-01", note="n", **images)
    rows = {}
    for name, table in sb._tables.items():
        calls = [("insert", c.args[0]) for c in table.insert.call_args_list]
        calls += [("update", c.args[0]) for c in table.update.call_args_list]
        rows[name] = [
            (op, {k: ("*" if k in ("ID", "id", "diet_recall_id", "created_at", "Time") else v) for k, v in row.items()})
            for op, row in calls
        ]
    return rows


@pytest.mark.parametrize("images,existing", [
    ({"image_url_pre": "http://pre", "image_url_post": None}, {}),
    ({"image_url_pre": "http://pre", "image_url_post": "http://post"}, {}),
    ({"image_url_pre": None, "image_url_post": "http://post"},
     {"DietRecall": [{"ID": "r1"}], "MealImageReview": [{"id": "v1", "review_status": "pending"}]}),
])
def test_v1_and_v2_photo_upload_write_the_same_rows(images, existing):
    from services.recall import log_recall_image
    from services.recall_v2 import log_recall_image_v2

    with patch("services.food_id_worker.enqueue_food_id_job"), \
         patch("services.food_id_worker.enqueue_food_id_job_post"), \
         patch("services.recall_v2.enqueue_reading_job") as enqueue:
        v1 = _written("services.recall", log_recall_image, _tables(existing), **images)
        v2 = _written("services.recall_v2", log_recall_image_v2, _tables(existing), **images)
    assert v1 == v2
    assert enqueue.call_count == sum(1 for url in images.values() if url)
