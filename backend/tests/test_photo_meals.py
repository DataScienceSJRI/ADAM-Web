"""A photo meal from upload to staff approval, against an in-memory stand-in for
Supabase. Values go through JSON on the way in, as they would over the wire."""

import copy
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from core.auth import get_current_user
from main import app
from routers import kpi
from services import meal_matching, photo_meals

KEYS = {
    "DietRecall": "ID", "DietRecallBuffer": "ID", "MealImageReview": "id",
    "PhotoMeal": "recall_id", "MealImageReading": "id",
}
DEFAULTS = {
    "PhotoMeal": {"feedback": None, "matches": None, "match_method": None, "staff_items": None},
    "MealImageReview": {"reviewed_foods_by_human": None, "reviewed_by": None, "reviewed_at": None},
}


class _Result:
    def __init__(self, data, count=None):
        self.data, self.count = data, count


class _Query:
    def __init__(self, db, name):
        self.db, self.name = db, name
        self.filters, self.op, self.payload, self.window, self.single = [], "select", None, None, False

    def select(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def eq(self, key, value):
        self.filters.append(lambda r: r.get(key) == value)
        return self

    def in_(self, key, values):
        values = list(values)
        self.filters.append(lambda r: r.get(key) in values)
        return self

    def ilike(self, key, pattern):
        self.filters.append(lambda r: str(r.get(key, "")).lower().startswith(pattern.rstrip("%").lower()))
        return self

    def is_(self, key, _null):
        self.filters.append(lambda r: r.get(key) is None)
        return self

    def gte(self, key, value):
        self.filters.append(lambda r: str(r.get(key, "")) >= value)
        return self

    def lte(self, key, value):
        self.filters.append(lambda r: str(r.get(key, "")) <= value)
        return self

    def limit(self, n):
        self.window = (0, n - 1)
        return self

    def range(self, first, last):
        self.window = (first, last)
        return self

    def maybe_single(self):
        self.single = True
        return self

    def insert(self, rows):
        self.op, self.payload = "insert", rows
        return self

    def upsert(self, rows):
        self.op, self.payload = "upsert", rows
        return self

    def update(self, fields):
        self.op, self.payload = "update", fields
        return self

    def delete(self):
        self.op = "delete"
        return self

    def execute(self):
        rows = self.db.rows.setdefault(self.name, [])
        key = KEYS.get(self.name)
        if self.op in ("insert", "upsert"):
            new = json.loads(json.dumps(self.payload))
            for row in new if isinstance(new, list) else [new]:
                if key == "id":
                    row.setdefault("id", str(uuid.uuid4()))
                if self.name == "MealImageReading" and any(
                    (r["client_reading_id"], r["attempt"]) == (row["client_reading_id"], row["attempt"])
                    for r in rows
                ):
                    raise APIError({"code": "23505", "message": "duplicate"})
                same = [r for r in rows if key and r.get(key) == row.get(key)]
                if same and self.op == "insert":
                    raise APIError({"code": "23505", "message": "duplicate"})
                if same:
                    same[0].update(row)
                else:
                    rows.append({**DEFAULTS.get(self.name, {}), **row})
            return _Result([copy.deepcopy(new)])
        found = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            fields = json.loads(json.dumps(self.payload))
            for r in found:
                r.update(fields)
        elif self.op == "delete":
            self.db.rows[self.name] = [r for r in rows if r not in found]
        count = len(found)
        if self.window:
            found = found[self.window[0] : self.window[1] + 1]
        data = copy.deepcopy(found)
        if self.single:
            return _Result(data[0] if data else None, count)
        return _Result(data, count)


class _DB:
    def __init__(self, **rows):
        self.rows = rows

    def table(self, name):
        return _Query(self, name)


@pytest.fixture
def db(monkeypatch):
    database = _DB(
        UserRoles=[
            {"user_id": "P001", "role": "participant", "is_active": True, "participant_id": "P001"},
            {"user_id": "staff", "role": "admin", "is_active": True},
        ],
        Recipe=[
            {"Recipe_Code": "IDLI", "Recipe_Name": "Idli", "Recipe_Category": "C1",
             "Carbohydrate_g": 24.0, "Energy_ENERC_KJ": 418.4},
            {"Recipe_Code": "SAMBAR", "Recipe_Name": "Sambar", "Recipe_Category": "C2",
             "Carbohydrate_g": 10.0, "Energy_ENERC_KJ": 836.8},
        ],
        RecipeTagging=[
            {"Recipe_Code": "IDLI", "Portion": 2.0, "Description": "piece", "Portion weight (g)": "100"},
            {"Recipe_Code": "SAMBAR", "Portion": 1.0, "Description": "katori", "Portion weight (g)": "nan"},
        ],
        SubCategory_foods_GI_GL=[{"Code": "C1", "GI_Avg": 50.0}, {"Code": "C2", "GI_Avg": 40.0}],
        low_cal_options=[],
        DietRecall=[],
    )
    for module in (
        "services.photo_meals", "services.recall", "routers.v2_reading", "routers.v2_app",
        "routers.recall", "routers.feedback", "core.roles",
    ):
        monkeypatch.setattr(f"{module}.get_supabase", lambda: database)
    monkeypatch.setattr("services.push.send_push", lambda **kwargs: None)
    monkeypatch.setattr("services.whatsapp_feedback.handle_diet_recall_entry", lambda *args: None)
    yield database
    app.dependency_overrides.clear()


def _client(user="P001"):
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def _model_item(name, grams, gi):
    return {
        "name": name, "confidence": 0.9, "point": {"x": 0.5, "y": 0.5},
        "portion": {"unit": "piece", "quantity": 2, "grams": grams}, "gi": gi,
        "nutrients_per_100g": {"kcal": 130, "protein_g": 4, "carbs_g": 27, "fat_g": 0.4}, "alternates": [],
    }


def _upload(client, reading_id="0b1f0d9e-3b0a-4b8e-9a53-0a6b8a1c2d3e", items=None, status="ok"):
    return client.post("/api/v2/recall/image", json={
        "plan_id": "plan", "meal_slot": "breakfast", "date": "2026-01-05", "image_url_pre": "http://photo",
        "reading": {
            "client_reading_id": reading_id, "model": "gpt-6-luna", "prompt_version": "adam-v1",
            "status": status, "prompt_tokens": 1000, "completion_tokens": 200,
            "items": [_model_item("idli", 100, 70), _model_item("sambar", 150, 40)] if items is None else items,
        },
    })


def _participant_item(item_id, name, grams, source="model", gi=70.0, **extra):
    return {
        "item_id": item_id, "source": source, "name": name, "unit": "piece", "quantity": 1.5, "grams": grams,
        "nutrients_per_100g": {"kcal": 130, "protein_g": 4, "carbs_g": 27, "fat_g": 0.4}, "gi": gi, **extra,
    }


def _rows(db):
    return sorted(db.rows["DietRecall"], key=lambda r: r["Food_Name"])


def _meal(db):
    return db.rows["PhotoMeal"][0]


def _review(db):
    review = db.rows["MealImageReview"][0]
    return review, json.loads(review["tracked_foods_by_ai"])


def test_upload_shows_the_phone_numbers_at_once_and_sends_nothing_twice(db):
    client = _client()
    first = _upload(client).json()
    again = _upload(client).json()

    assert first == again
    assert len(db.rows["MealImageReading"]) == 1 and len(db.rows["PhotoMeal"]) == 1
    assert db.rows["MealImageReading"][0]["cost_usd"] > 0
    assert [r["Food_Name"] for r in _rows(db)] == ["idli", "sambar"]
    idli = _rows(db)[0]
    assert (idli["Energy_Kcal"], idli["GL"]) == (130, 18.9)  # 70 x 27 g / 100
    assert idli["verified_by_coordinator"] is False and idli.get("Food_Name_desc") is None
    assert _meal(db)["match_status"] == "none"
    review, ai = _review(db)
    assert review["review_status"] == "pending" and ai["engine"] == "phone"
    assert [f["name"] for f in ai["foods"]] == ["idli", "sambar"]


def test_a_failed_reading_still_saves_the_meal(db):
    body = _upload(_client(), items=[], status="failed").json()
    assert [r["Food_Name"] for r in db.rows["DietRecall"]] == ["Pending"]
    assert db.rows["DietRecall"][0]["ID"] == body["recall_id"]
    assert "enter the foods by hand" in _review(db)[1]["flags"][0]


def test_try_again_replaces_a_failed_reading_and_keeps_both(db):
    client = _client()
    first = _upload(client, items=[], status="failed").json()
    again = _upload(client).json()
    _upload(client)  # the same one again adds nothing

    assert again == first
    assert [(r["attempt"], r["status"]) for r in db.rows["MealImageReading"]] == [(1, "failed"), (2, "ok")]
    assert [r["Food_Name"] for r in _rows(db)] == ["idli", "sambar"]
    assert _meal(db)["reading_status"] == "ok" and _review(db)[1]["flags"] == []
    staff = _client("staff").get(f"/api/v2/feedback/reviews/{first['review_id']}/meal").json()
    assert staff["reading"]["attempt"] == 2 and staff["reading"]["status"] == "ok"


def test_try_again_leaves_the_participants_own_list_alone(db):
    client = _client()
    recall_id = _upload(client, items=[], status="failed").json()["recall_id"]
    client.put(f"/api/v2/recall/{recall_id}/items", json={"items": [
        _participant_item("c", "banana", 100.0, source="added"),
    ]})
    _upload(client)
    assert [r["Food_Name"] for r in db.rows["DietRecall"]] == ["banana"]
    assert _meal(db)["reading_status"] == "ok"


def test_someone_elses_reading_id_is_refused(db):
    _upload(_client())
    assert _upload(_client("P002")).status_code == 409


def test_edits_rewrite_the_rows_and_history_is_one_entry(db):
    client = _client()
    recall_id = _upload(client).json()["recall_id"]
    items = [
        _participant_item("a", "idli", 75.0),
        _participant_item("b", "sambar", 150.0, removed=True),
        _participant_item("c", "banana", 100.0, source="added", gi=None),
    ]
    response = client.put(f"/api/v2/recall/{recall_id}/items", json={"confirmed": True, "items": items})
    assert response.json()["match_status"] == "none"
    assert [r["Food_Name"] for r in _rows(db)] == ["banana", "idli"]

    history = client.get("/api/v2/recall").json()
    assert history["total"] == 1
    entry = history["items"][0]
    assert entry["id"] == recall_id and entry["food_name"] == "idli, banana"
    assert entry["energy_kcal"] == 228 and entry["gl"] is None  # one GI unknown: not guessed
    assert [i["item_id"] for i in entry["items"]] == ["a", "b", "c"]


def test_someone_else_cannot_edit_the_meal(db):
    recall_id = _upload(_client()).json()["recall_id"]
    response = _client("P002").put(f"/api/v2/recall/{recall_id}/items", json={"items": []})
    assert response.status_code == 404


def _matcher(dishes):
    codes = {"idli": "IDLI", "sambar": "SAMBAR"}
    return [{"item_id": d["item_id"], "recipe_code": codes.get(d["name"]), "confidence": 0.9} for d in dishes]


def test_matching_gives_the_first_tick_and_changes_no_figure(db, monkeypatch):
    monkeypatch.setattr(meal_matching, "match_dishes", _matcher)
    client = _client()
    _upload(client)

    assert _meal(db)["match_status"] == "matched"
    idli, sambar = _rows(db)
    assert (idli.get("Food_Name_desc"), idli["Energy_Kcal"], idli["GL"]) == (None, 130, 18.9)
    assert (sambar.get("Food_Name_desc"), sambar["Energy_Kcal"], sambar["GL"]) == (None, 195, 16.2)
    entry = client.get("/api/v2/recall").json()["items"][0]
    assert (entry["food_name"], entry["energy_kcal"], entry["reviewed_items"]) == ("idli, sambar", 325, None)
    ai = _review(db)[1]
    assert ai["match_status"] == "matched" and ai["foods"][0]["match"]["matched"]["recipe_code"] == "IDLI"

    # Accepting the matches as they are is what brings in the study values.
    review_id = db.rows["MealImageReview"][0]["id"]
    response = _client("staff").patch(f"/api/v1/feedback/reviews/{review_id}", json={"action": "approve"})
    assert response.status_code == 200, response.text
    idli, sambar = _rows(db)
    # 100 g is one portion (2 pieces): 100 kcal, GI 50 x 24 g carbs.
    assert (idli["Food_Name_desc"], idli["Food_Qty"], idli["Energy_Kcal"], idli["GL"]) == ("IDLI", 2.0, 100, 12.0)
    # Sambar has no portion weight: grams are not read as a count of katori.
    assert sambar.get("Food_Name_desc") is None and sambar["Energy_Kcal"] == 195
    assert sambar["GL"] == pytest.approx(40 * 27 * 150 / 10000)  # study GI, phone carbs


def test_a_late_match_for_an_old_list_is_dropped(db, monkeypatch):
    recall_id = _upload(_client()).json()["recall_id"]
    monkeypatch.setattr(meal_matching, "match_dishes", _matcher)
    photo_meals.run_matching(recall_id, revision=5)
    assert _meal(db)["match_status"] == "none"


def test_staff_approval_gives_two_ticks_and_an_edit_clears_them(db):
    client = _client()
    recall_id = _upload(client).json()["recall_id"]
    review_id = db.rows["MealImageReview"][0]["id"]
    reviewed = [
        {"item_id": "model-0", "recipe_code": "IDLI", "recipe_name": "Idli", "quantity": 3, "unit": "piece",
         "gi": 80},
        {"item_id": "model-1", "recipe_code": None, "recipe_name": "sambar", "quantity": 75, "unit": "g"},
    ]
    response = _client("staff").patch(
        f"/api/v1/feedback/reviews/{review_id}",
        json={"action": "approve", "reviewed_foods_by_human": json.dumps(reviewed)},
    )
    assert response.status_code == 200, response.text

    assert _meal(db)["match_status"] == "verified"
    # The participant now sees the staff's version, and it adds up to the meal.
    entry = _client().get("/api/v2/recall").json()["items"][0]
    assert (entry["food_name"], entry["energy_kcal"]) == ("Idli, sambar", 248)
    assert [(d["item_id"], d["name"], d["energy_kcal"]) for d in entry["reviewed_items"]] == [
        ("model-0", "Idli", 150), ("model-1", "sambar", 98),
    ]
    assert [i["name"] for i in entry["items"]] == ["idli", "sambar"]  # their own list is kept
    idli, sambar = _rows(db)
    assert (idli["Food_Qty"], idli["Energy_Kcal"], idli["GL"]) == (3.0, 150, 28.8)  # 1.5 portions, GI 80
    assert sambar["Energy_Kcal"] == 98 and sambar["verified_by_coordinator"] is True
    assert db.rows["DietRecallBuffer"] == []
    review = db.rows["MealImageReview"][0]
    assert review["review_status"] == "approved" and json.loads(review["tracked_foods_by_ai"])["match_status"] == "verified"

    # The same list again changes nothing; a changed one clears the ticks.
    same = _meal(db)["items"]
    client = _client()
    client.put(f"/api/v2/recall/{recall_id}/items", json={"confirmed": True, "items": same})
    assert _meal(db)["match_status"] == "verified"
    client.put(f"/api/v2/recall/{recall_id}/items", json={"items": [_participant_item("a", "idli", 50.0)]})
    assert _meal(db)["match_status"] == "none"
    assert [r["Food_Name"] for r in db.rows["DietRecall"]] == ["idli"]
    assert db.rows["MealImageReview"][0]["review_status"] == "pending"
    assert len(db.rows["DietRecallBuffer"]) == 1
    assert len(db.rows["MealImageReading"]) == 1  # what the model said is untouched


def test_bulk_approval_needs_a_recipe(db):
    _upload(_client())
    review_id = db.rows["MealImageReview"][0]["id"]
    response = _client("staff").patch(f"/api/v1/feedback/reviews/{review_id}", json={"action": "approve"})
    assert response.status_code == 400
    assert db.rows["MealImageReview"][0]["review_status"] == "pending"


@pytest.mark.parametrize("action", ["identify", "analyse", "check_consumption"])
def test_a_phone_meal_cannot_be_re_run(db, action):
    _upload(_client())
    review_id = db.rows["MealImageReview"][0]["id"]
    response = _client("staff").patch(f"/api/v1/feedback/reviews/{review_id}", json={"action": action})
    assert response.status_code == 409


def test_no_food_keeps_the_meal_and_counts_nothing(db):
    client = _client()
    recall_id = _upload(client).json()["recall_id"]
    review_id = db.rows["MealImageReview"][0]["id"]
    response = _client("staff").patch(f"/api/v1/feedback/reviews/{review_id}", json={"action": "no_food"})
    assert response.status_code == 200, response.text

    [row] = db.rows["DietRecall"]
    assert (row["ID"], row["Food_Name"], row["Energy_Kcal"], row["GL"]) == (recall_id, "No food", 0, 0)
    assert row["verified_by_coordinator"] is True and db.rows["DietRecallBuffer"] == []
    assert db.rows["MealImageReview"][0]["review_status"] == "approved"

    entry = _client().get("/api/v2/recall").json()["items"][0]
    assert (entry["match_status"], entry["no_food"], entry["energy_kcal"], entry["gl"]) == ("verified", True, 0, 0)
    assert entry["reviewed_items"] == []
    assert [i["name"] for i in entry["items"]] == ["idli", "sambar"]  # their own list is kept
    assert _client("staff").get(f"/api/v2/feedback/reviews/{review_id}/meal").json()["no_food"] is True

    # A changed list asks staff again.
    client = _client()
    client.put(f"/api/v2/recall/{recall_id}/items", json={"items": [_participant_item("a", "idli", 50.0)]})
    assert db.rows["MealImageReview"][0]["review_status"] == "pending"
    assert client.get("/api/v2/recall").json()["items"][0]["no_food"] is False


def test_a_phone_meal_cannot_be_rejected(db):
    _upload(_client())
    review_id = db.rows["MealImageReview"][0]["id"]
    response = _client("staff").patch(f"/api/v1/feedback/reviews/{review_id}", json={"action": "reject"})
    assert response.status_code == 400 and "No food" in response.json()["detail"]
    assert db.rows["MealImageReview"][0]["review_status"] == "pending"
    assert len(db.rows["DietRecall"]) == 2


def test_the_participant_deleting_the_meal_removes_every_dish(db):
    client = _client()
    recall_id = _upload(client).json()["recall_id"]
    assert client.delete(f"/api/v1/recall/{recall_id}").status_code == 200
    assert db.rows["DietRecall"] == [] and db.rows["MealImageReview"] == []
    assert _meal(db)["state"] == "deleted"


def test_the_staff_view_of_a_meal(db):
    _upload(_client())
    review_id = db.rows["MealImageReview"][0]["id"]
    body = _client("staff").get(f"/api/v2/feedback/reviews/{review_id}/meal").json()
    assert [i["name"] for i in body["items"]] == ["idli", "sambar"]
    assert body["items"][0]["gl"] == pytest.approx(18.9)
    assert body["reading"]["items"][0]["name"] == "idli"


def test_the_key_goes_only_to_study_accounts(db, monkeypatch):
    monkeypatch.setenv("READING_OPENAI_API_KEY", "sk-reading")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-server")
    monkeypatch.delenv("READING_DAILY_CAP", raising=False)
    monkeypatch.delenv("READING_PAUSED", raising=False)
    response = _client().get("/api/v2/reading/config")
    assert response.json()["api_key"] == "sk-reading" and response.json()["enabled"] is True
    assert response.headers["cache-control"] == "no-store"
    assert _client("stranger").get("/api/v2/reading/config").status_code == 403

    monkeypatch.delenv("READING_OPENAI_API_KEY")
    body = _client().get("/api/v2/reading/config").json()
    assert body["enabled"] is False and body["api_key"] is None  # never the server's own key


def test_no_key_once_the_daily_limit_is_reached(db, monkeypatch):
    monkeypatch.setenv("READING_OPENAI_API_KEY", "sk-reading")
    monkeypatch.setenv("READING_DAILY_CAP", "1")
    later = "2999-01-01T00:00:00+00:00"
    db.rows["MealImageReading"] = [{"user_id": "P001", "created_at": later, "model": None}]  # a barcode
    assert _client().get("/api/v2/reading/config").json()["remaining_today"] == 1
    db.rows["MealImageReading"].append({"user_id": "P001", "created_at": later, "model": "gpt-6-luna"})
    body = _client().get("/api/v2/reading/config").json()
    assert body["remaining_today"] == 0 and body["api_key"] is None


def test_a_photo_meals_energy_counts_and_changes_only_when_staff_confirm(db, monkeypatch):
    monkeypatch.setattr("routers.kpi.get_supabase", lambda: db)
    monkeypatch.setattr("routers.kpi.build_profile", lambda *_args: None)

    def energy():
        rows = kpi.build_daily_nutrient_summary("P001", "2026-01-05")
        return next(r["Intake"] for r in rows if r["Nutrient"] == kpi.NUTRIENT_LABELS["Energy_ENERC_Kcal"])

    _upload(_client())
    # A row with no recipe code that is not from a photo counts for nothing, as before.
    db.rows["DietRecall"].append(
        {"ID": "other", "user_id": "P001", "Date": "2026-01-05", "Food_Name_desc": None, "Energy_Kcal": 999}
    )
    assert energy() == 325  # 100 g and 150 g at the phone's 130 kcal per 100 g

    monkeypatch.setattr(meal_matching, "match_dishes", _matcher)
    photo_meals.run_matching(_meal(db)["recall_id"], _meal(db)["revision"])
    assert _meal(db)["match_status"] == "matched" and energy() == 325
    photo_meals.verify(_meal(db)["recall_id"], None, "staff")
    assert energy() == 295  # idli now from its recipe (100), sambar still from the phone (195)


def test_menu_gaps_looks_at_today_onwards_not_any_week(db):
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    for user in ("ENDED", "NEW", "NEVER"):
        db.rows["UserRoles"].append(
            {"user_id": user, "role": "participant", "participant_id": user, "is_active": True}
        )
    db.rows["BE_Onboarding_Sessions"] = [{"user_id": "ENDED"}, {"user_id": "NEW"}]
    db.rows["Recommendation"] = [
        {"Pkey": 1, "user_id": "ENDED", "Date": str(today - timedelta(days=1)), "is_outside_food": False},
        {"Pkey": 2, "user_id": "NEW", "Date": str(today + timedelta(days=1)), "is_outside_food": False},
    ]
    body = _client("staff").get("/api/v2/users/menu-gaps").json()
    assert body["user_ids"] == ["ENDED"]  # NEVER has not onboarded; the page already says "No plan"
