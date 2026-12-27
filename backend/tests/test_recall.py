"""Unit tests for all recall router endpoints.

Strategy:
  - get_current_user is overridden via FastAPI dependency_overrides → no JWT needed
  - For POST /log and POST /image: log_recall / log_recall_image are patched at
    the router import level so Supabase is never touched.
  - For GET, PUT, DELETE: get_supabase is patched; the _sb() helper returns a
    MagicMock chain where every method returns self and execute() yields .data/.count.
"""

import pytest
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient

from main import app
from core.auth import get_current_user

TEST_USER = "user@test.com"
BASE = "/api/v1/recall"


# ─── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _auth():
    """Replace JWT auth with a fixed test user for all tests in this module."""
    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


def _sb(data=None, count=None):
    """Return a mock Supabase client where every chain call returns self.

    execute() returns an object with .data and .count set to the supplied values.
    """
    m = MagicMock()
    result = MagicMock()
    result.data = [] if data is None else data
    result.count = count
    for meth in ("table", "select", "eq", "neq", "is_", "in_", "order",
                 "range", "limit", "update", "delete", "insert", "upsert"):
        getattr(m, meth).return_value = m
    m.execute.return_value = result
    return m


def _multi_sb(table_data: dict):
    """Return a mock Supabase client where .table(name) yields a distinct,
    persistent mock per table name — every op on that table (select/insert/
    update/delete) returns table_data.get(name, []) from execute(), and each
    table's insert/update/delete calls can be asserted independently via
    sb._tables[name]. Needed wherever a function under test touches more than
    one table (e.g. reads DietRecallBuffer, writes DietRecall, patches
    MealImageReview) — the single-table _sb() can't distinguish between them.
    """
    m = MagicMock()
    table_mocks: dict = {}

    def table_side_effect(name):
        if name not in table_mocks:
            tm = MagicMock()
            result = MagicMock()
            result.data = table_data.get(name, [])
            for meth in ("select", "eq", "neq", "is_", "in_", "order",
                         "range", "limit", "update", "delete", "insert", "upsert"):
                getattr(tm, meth).return_value = tm
            tm.execute.return_value = result
            table_mocks[name] = tm
        return table_mocks[name]

    m.table.side_effect = table_side_effect
    m._tables = table_mocks
    return m


# ─── POST /recall/log ─────────────────────────────────────────────────────────

class TestPostRecallLog:
    _BASE_PAYLOAD = {"plan_id": "plan-1", "meal_slot": "breakfast"}

    def test_recall_returns_recall_ids(self, client):
        with patch("routers.recall.log_recall", return_value=["id-a", "id-b"]):
            r = client.post(f"{BASE}/log", json=self._BASE_PAYLOAD)
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "recall_ids": ["id-a", "id-b"]}

    def test_multiple_recipes(self, client):
        with patch("routers.recall.log_recall", return_value=["id-c", "id-d"]) as fn:
            r = client.post(f"{BASE}/log", json={
                "plan_id": "plan-1",
                "meal_slot": "lunch",
                "recipe_codes": ["R001", "R002"],
                "actual_quantities": ["0.8", "1.0"],
            })
        assert r.status_code == 200
        kw = fn.call_args.kwargs
        assert kw["recipe_codes"] == ["R001", "R002"]
        assert kw["actual_quantities"] == ["0.8", "1.0"]

    def test_skipped_meal_passes_none_codes(self, client):
        with patch("routers.recall.log_recall", return_value=["skip-id"]) as fn:
            r = client.post(f"{BASE}/log", json={
                "plan_id": "plan-1",
                "meal_slot": "dinner",
            })
        assert r.status_code == 200
        kw = fn.call_args.kwargs
        assert kw["recipe_codes"] is None
        assert kw["actual_quantities"] is None

    def test_legacy_single_recipe_field_normalised(self, client):
        with patch("routers.recall.log_recall", return_value=["leg-id"]) as fn:
            client.post(f"{BASE}/log", json={
                "plan_id": "plan-1",
                "meal_slot": "breakfast",
                "recipe_code": "R999",
                "actual_quantity": "1.5",
            })
        kw = fn.call_args.kwargs
        assert kw["recipe_codes"] == ["R999"]
        assert kw["actual_quantities"] == ["1.5"]

    def test_recipe_codes_plural_takes_priority_over_legacy(self, client):
        with patch("routers.recall.log_recall", return_value=["pri-id"]) as fn:
            client.post(f"{BASE}/log", json={
                "plan_id": "plan-1",
                "meal_slot": "breakfast",
                "recipe_code": "OLD",
                "recipe_codes": ["NEW1", "NEW2"],
            })
        assert fn.call_args.kwargs["recipe_codes"] == ["NEW1", "NEW2"]

    def test_user_id_comes_from_token(self, client):
        with patch("routers.recall.log_recall", return_value=["u-id"]) as fn:
            client.post(f"{BASE}/log", json=self._BASE_PAYLOAD)
        assert fn.call_args.kwargs["user_id"] == TEST_USER

    def test_optional_date_forwarded(self, client):
        with patch("routers.recall.log_recall", return_value=["d-id"]) as fn:
            client.post(f"{BASE}/log", json={**self._BASE_PAYLOAD, "date": "2026-06-10"})
        assert fn.call_args.kwargs["date"] == "2026-06-10"

    def test_missing_plan_id_returns_422(self, client):
        r = client.post(f"{BASE}/log", json={"meal_slot": "breakfast"})
        assert r.status_code == 422

    def test_invalid_meal_slot_returns_422(self, client):
        r = client.post(f"{BASE}/log", json={**self._BASE_PAYLOAD, "meal_slot": "brunch"})
        assert r.status_code == 422


# ─── GET /recall ──────────────────────────────────────────────────────────────

class TestGetRecall:
    _ROW = {
        "ID": "r1",
        "Date": "2026-06-01",
        "meal_slot": "breakfast",
        "Food_Name": "Idli",
        "Food_Qty": 1.0,
        "Energy_Kcal": 150,
        "notes": None,
    }

    def test_returns_items_and_total(self, client):
        sb = _sb(data=[self._ROW], count=1)
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.get(BASE)
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1
        assert body["items"][0]["food_name"] == "Idli"
        assert body["items"][0]["id"] == "r1"

    def test_empty_results(self, client):
        sb = _sb(data=[], count=0)
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.get(BASE)
        assert r.json() == {"items": [], "total": 0}

    def test_scoped_to_current_user(self, client):
        sb = _sb(data=[], count=0)
        with patch("routers.recall.get_supabase", return_value=sb):
            client.get(BASE)
        eq_calls = [c.args for c in sb.eq.call_args_list]
        assert ("user_id", TEST_USER) in eq_calls

    def test_date_filter_applied(self, client):
        sb = _sb(data=[], count=0)
        with patch("routers.recall.get_supabase", return_value=sb):
            client.get(BASE, params={"date": "2026-06-01"})
        sb.eq.assert_any_call("Date", "2026-06-01")

    def test_meal_slot_filter_applied(self, client):
        sb = _sb(data=[], count=0)
        with patch("routers.recall.get_supabase", return_value=sb):
            client.get(BASE, params={"meal_slot": "lunch"})
        sb.eq.assert_any_call("meal_slot", "lunch")

    # Every row is fetched and sorted here (by date, then meal), then cut into pages.
    ROWS = [{"ID": str(n), "Date": f"2026-05-{n:02d}", "meal_slot": "lunch"} for n in range(1, 26)]

    def test_default_page_is_the_twenty_newest(self, client):
        with patch("routers.recall.get_supabase", return_value=_sb(data=self.ROWS)):
            body = client.get(BASE).json()
        assert [i["id"] for i in body["items"]] == [str(n) for n in range(25, 5, -1)]
        assert body["total"] == 25

    def test_offset_and_limit_cut_the_sorted_list(self, client):
        with patch("routers.recall.get_supabase", return_value=_sb(data=self.ROWS)):
            body = client.get(BASE, params={"offset": 10, "limit": 5}).json()
        assert [i["id"] for i in body["items"]] == ["15", "14", "13", "12", "11"]
        assert body["total"] == 25

    def test_limit_out_of_bounds_returns_422(self, client):
        r = client.get(BASE, params={"limit": 200})
        assert r.status_code == 422

    def test_negative_offset_returns_422(self, client):
        r = client.get(BASE, params={"offset": -1})
        assert r.status_code == 422


# ─── PUT /recall/{recall_id} ──────────────────────────────────────────────────

class TestPutRecall:
    _ID = "recall-xyz"

    @pytest.fixture(autouse=True)
    def _no_recipe_behind_the_entry(self):
        """A new quantity recalculates energy and GL from the recipe; there is none here."""
        with patch("routers.recall.compute_energy_for_quantity", return_value=None), \
             patch("routers.recall.compute_gl_for_quantity", return_value=None):
            yield

    def test_update_notes_returns_ok(self, client):
        sb = _sb(data=[{"ID": self._ID}])
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.put(f"{BASE}/{self._ID}", json={"notes": "ate less"})
        assert r.status_code == 200
        assert r.json() == {"status": "updated", "id": self._ID}

    def test_update_food_qty(self, client):
        sb = _sb(data=[{"ID": self._ID}])
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.put(f"{BASE}/{self._ID}", json={"food_qty": "0.75"})
        assert r.status_code == 200
        sb.update.assert_called_once_with({"Food_Qty": "0.75"})

    def test_multiple_fields_at_once(self, client):
        sb = _sb(data=[{"ID": self._ID}])
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.put(f"{BASE}/{self._ID}", json={"notes": "less", "food_qty": "0.5"})
        assert r.status_code == 200
        sb.update.assert_called_once_with({"Food_Qty": "0.5", "notes": "less"})

    def test_no_fields_returns_400(self, client):
        r = client.put(f"{BASE}/{self._ID}", json={})
        assert r.status_code == 400
        assert "No fields" in r.json()["detail"]

    def test_recall_not_found_returns_404(self, client):
        sb = _sb(data=[])
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.put(f"{BASE}/{self._ID}", json={"notes": "x"})
        assert r.status_code == 404

    def test_update_is_user_scoped(self, client):
        sb = _sb(data=[{"ID": self._ID}])
        with patch("routers.recall.get_supabase", return_value=sb):
            client.put(f"{BASE}/{self._ID}", json={"notes": "x"})
        eq_calls = [c.args for c in sb.eq.call_args_list]
        assert ("ID", self._ID) in eq_calls
        assert ("user_id", TEST_USER) in eq_calls


# ─── DELETE /recall/{recall_id} ───────────────────────────────────────────────

class TestDeleteRecall:
    _ID = "del-xyz"

    def test_delete_returns_ok(self, client):
        sb = _sb(data=[{"ID": self._ID}])
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.delete(f"{BASE}/{self._ID}")
        assert r.status_code == 200
        assert r.json() == {"status": "deleted", "id": self._ID}

    def test_not_found_returns_404(self, client):
        sb = _sb(data=[])
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.delete(f"{BASE}/{self._ID}")
        assert r.status_code == 404

    def test_delete_is_user_scoped(self, client):
        sb = _sb(data=[{"ID": self._ID}])
        with patch("routers.recall.get_supabase", return_value=sb):
            client.delete(f"{BASE}/{self._ID}")
        eq_calls = [c.args for c in sb.eq.call_args_list]
        assert ("ID", self._ID) in eq_calls
        assert ("user_id", TEST_USER) in eq_calls

    def test_delete_calls_delete_not_update(self, client):
        sb = _sb(data=[{"ID": self._ID}])
        with patch("routers.recall.get_supabase", return_value=sb):
            client.delete(f"{BASE}/{self._ID}")
        sb.delete.assert_called_once()
        sb.update.assert_not_called()


# ─── POST /recall/image ───────────────────────────────────────────────────────

class TestPostRecallImage:
    _BASE = {"plan_id": "plan-1", "meal_slot": "breakfast"}

    def test_pre_image_only(self, client):
        with patch("routers.recall.log_recall_image", return_value=("rc-1", "rv-1")) as fn:
            r = client.post(f"{BASE}/image", json={
                **self._BASE,
                "image_url_pre": "https://storage/pre.jpg",
            })
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "recall_id": "rc-1", "review_id": "rv-1"}
        kw = fn.call_args.kwargs
        assert kw["image_url_pre"] == "https://storage/pre.jpg"
        assert kw["image_url_post"] is None

    def test_post_image_only_triggers_upsert_path(self, client):
        with patch("routers.recall.log_recall_image", return_value=("rc-2", "rv-2")) as fn:
            r = client.post(f"{BASE}/image", json={
                **self._BASE,
                "image_url_post": "https://storage/post.jpg",
            })
        assert r.status_code == 200
        kw = fn.call_args.kwargs
        assert kw["image_url_pre"] is None
        assert kw["image_url_post"] == "https://storage/post.jpg"

    def test_both_images_in_one_request(self, client):
        with patch("routers.recall.log_recall_image", return_value=("rc-3", "rv-3")) as fn:
            r = client.post(f"{BASE}/image", json={
                **self._BASE,
                "image_url_pre": "https://storage/pre.jpg",
                "image_url_post": "https://storage/post.jpg",
            })
        assert r.status_code == 200
        kw = fn.call_args.kwargs
        assert kw["image_url_pre"] == "https://storage/pre.jpg"
        assert kw["image_url_post"] == "https://storage/post.jpg"

    def test_user_and_plan_id_forwarded(self, client):
        with patch("routers.recall.log_recall_image", return_value=("rc-4", "rv-4")) as fn:
            client.post(f"{BASE}/image", json={
                **self._BASE,
                "image_url_pre": "https://storage/pre.jpg",
            })
        kw = fn.call_args.kwargs
        assert kw["user_id"] == TEST_USER
        assert kw["plan_id"] == "plan-1"

    def test_meal_slot_snacks_accepted(self, client):
        with patch("routers.recall.log_recall_image", return_value=("rc-5", "rv-5")):
            r = client.post(f"{BASE}/image", json={
                "plan_id": "plan-1",
                "meal_slot": "snacks",
                "image_url_pre": "https://storage/pre.jpg",
            })
        assert r.status_code == 200

    def test_missing_plan_id_returns_422(self, client):
        r = client.post(f"{BASE}/image", json={"meal_slot": "breakfast", "image_url_pre": "url"})
        assert r.status_code == 422

    def test_invalid_meal_slot_returns_422(self, client):
        r = client.post(f"{BASE}/image", json={**self._BASE, "meal_slot": "brunch", "image_url_pre": "url"})
        assert r.status_code == 422


# ─── GET /recall/pending ───────────────────────────────────────────────────────

class TestGetPendingRecalls:
    def test_returns_pending_items(self, client):
        sb = _sb(data=[{
            "ID": "buf-1", "Date": "2026-06-01", "meal_slot": "breakfast",
            "image_url_pre": "https://storage/pre.jpg", "image_url_post": None,
            "status": "pending",
        }])
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.get(f"{BASE}/pending")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1
        assert body["items"][0]["id"] == "buf-1"
        assert body["items"][0]["status"] == "pending"

    def test_empty(self, client):
        sb = _sb(data=[])
        with patch("routers.recall.get_supabase", return_value=sb):
            r = client.get(f"{BASE}/pending")
        assert r.json() == {"items": [], "total": 0}

    def test_scoped_to_current_user(self, client):
        sb = _sb(data=[])
        with patch("routers.recall.get_supabase", return_value=sb):
            client.get(f"{BASE}/pending")
        sb.eq.assert_any_call("user_id", TEST_USER)

    def test_queries_buffer_table(self, client):
        sb = _sb(data=[])
        with patch("routers.recall.get_supabase", return_value=sb):
            client.get(f"{BASE}/pending")
        sb.table.assert_any_call("DietRecallBuffer")


# ─── services.recall.approve_review_diet_recall / reject_review_diet_recall ───

class TestApproveReviewDietRecall:
    _BASE_ROW = {
        "user_id": "u1", "Date": "2026-06-01", "Time": "08:00:00",
        "plan_id": "p1", "meal_slot": "breakfast",
        "image_url_pre": "https://storage/pre.jpg", "image_url_post": None,
    }

    def test_updates_pending_row_in_place_and_clears_buffer(self):
        from services.recall import approve_review_diet_recall
        sb = _multi_sb({"DietRecall": [self._BASE_ROW]})
        with patch("services.recall.get_supabase", return_value=sb), \
             patch("services.recall.build_diet_recall_food_rows",
                   return_value=[{"Food_Name": "Idli", "Food_Name_desc": "A1"}]):
            result = approve_review_diet_recall("rec-1", [{"recipe_code": "A1", "quantity": 1, "unit": "srv"}])

        assert result is True

        sb._tables["DietRecall"].update.assert_called_once()
        updated = sb._tables["DietRecall"].update.call_args.args[0]
        assert updated["Food_Name_desc"] == "A1"
        assert updated["notes"] == "verified"
        assert updated["verified_by_coordinator"] is True
        # ID/user_id/meal_slot etc. are NOT overwritten by an update() call — the
        # row keeps its identity, unlike the old insert-a-new-row approach.
        assert "ID" not in updated

        sb._tables["DietRecall"].insert.assert_not_called()
        sb._tables["DietRecallBuffer"].delete.assert_called_once()

    def test_multiple_foods_updates_first_row_and_inserts_the_rest(self):
        from services.recall import approve_review_diet_recall
        sb = _multi_sb({"DietRecall": [self._BASE_ROW]})
        with patch("services.recall.get_supabase", return_value=sb), \
             patch("services.recall.build_diet_recall_food_rows", return_value=[
                 {"Food_Name": "Idli", "Food_Name_desc": "A1"},
                 {"Food_Name": "Sambar", "Food_Name_desc": "A2"},
             ]):
            approve_review_diet_recall("rec-1", [{"recipe_code": "A1"}, {"recipe_code": "A2"}])

        sb._tables["DietRecall"].update.assert_called_once()
        assert sb._tables["DietRecall"].update.call_args.args[0]["Food_Name_desc"] == "A1"
        sb._tables["DietRecall"].insert.assert_called_once()
        inserted = sb._tables["DietRecall"].insert.call_args.args[0]
        assert inserted["Food_Name_desc"] == "A2"
        assert inserted["user_id"] == "u1"  # base row fields carried over

    def test_no_confirmed_foods_returns_false(self):
        from services.recall import approve_review_diet_recall
        sb = _multi_sb({"DietRecall": [self._BASE_ROW]})
        with patch("services.recall.get_supabase", return_value=sb), \
             patch("services.recall.build_diet_recall_food_rows", return_value=[]):
            result = approve_review_diet_recall("rec-1", [])
        assert result is False
        # Returns before touching Supabase at all when there's nothing to write.
        assert "DietRecall" not in sb._tables


class TestRejectReviewDietRecall:
    def test_deletes_from_both_tables(self):
        from services.recall import reject_review_diet_recall
        sb = _multi_sb({})
        with patch("services.recall.get_supabase", return_value=sb):
            reject_review_diet_recall("rec-1")
        sb._tables["DietRecall"].delete.assert_called_once()
        sb._tables["DietRecallBuffer"].delete.assert_called_once()


def test_custom_recipe_is_saved_under_its_name_not_its_code():
    from services.recall import build_diet_recall_food_rows

    sb = MagicMock()
    sb.table.return_value.select.return_value.in_.return_value.execute.return_value = MagicMock(data=[])
    with patch("services.recall.get_supabase", return_value=sb), patch("services.recall.fetch_base_gl_map", return_value={}):
        named = build_diet_recall_food_rows([{"recipe_code": "CUST_REC_3", "recipe_name": "Fried Okra", "quantity": 90, "unit": "g"}])
        unnamed = build_diet_recall_food_rows([{"recipe_code": "CUST_REC_3", "quantity": 90, "unit": "g"}])
    assert named[0]["Food_Name"] == "Fried Okra"
    assert unnamed[0]["Food_Name"] == "Custom dish"
