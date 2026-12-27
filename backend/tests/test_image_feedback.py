"""Picture feedback: what is accepted, who it is filed under, safe retries,
removal with the participant, and what the admin reads back."""
import csv
import io
import uuid

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

import main
from core.auth import get_current_user
from core.roles import get_current_role
from routers import image_feedback
from services.user_admin import delete_participant_data
from tests.fake_db import FakeDB

URL = "/api/v2/image-feedback"
SHA = "AB" * 32


class _Db(FakeDB):
    """FakeDB with the table's unique client_feedback_id."""

    def table(self, name):
        query = super().table(name)
        run = query.execute

        def execute():
            if name == "ImageFeedback" and query.action == "insert" and any(
                r["client_feedback_id"] == query.payload["client_feedback_id"]
                for r in self.tables.get(name, [])
            ):
                raise APIError({"code": "23505", "message": "duplicate key"})
            return run()

        query.execute = execute
        return query


@pytest.fixture
def db(use_db):
    return use_db(_Db())


@pytest.fixture
def send():
    client = TestClient(main.app, raise_server_exceptions=False, client=("image-feedback", 50000))

    def post(body, user="A001"):
        main.app.dependency_overrides[get_current_user] = lambda: user
        return client.post(URL, json=body)

    yield post
    main.app.dependency_overrides.clear()


def answer(**changes):
    return {
        "client_feedback_id": str(uuid.uuid4()), "picture_kind": "dish", "code": "A123",
        "rating": 2, "issues": ["wrong_dish", "other"], "note": "this is upma",
        "variant": "large", "image_version": 3, "image_sha256": SHA, "shown_px": 330,
        "app_version": "2.0.0+13", **changes,
    }


def test_an_answer_is_stored_under_the_signed_in_participant(db, send):
    body = answer(user_id="SOMEONE_ELSE")
    response = send(body)
    assert (response.status_code, response.json()) == (200, {"status": "ok"})
    [row] = db.tables["ImageFeedback"]
    assert row == {
        **{k: v for k, v in body.items() if k != "user_id"},
        "user_id": "A001", "image_sha256": SHA.lower(),
    }


def test_the_optional_fields_may_be_null_and_issues_empty(db, send):
    body = answer(note=None, image_sha256=None, shown_px=None, app_version=None, issues=[])
    assert send(body).status_code == 200
    [row] = db.tables["ImageFeedback"]
    assert (row["note"], row["image_sha256"], row["shown_px"], row["app_version"], row["issues"]) == (None, None, None, None, [])


def test_blank_and_unstorable_text_and_repeated_issues_are_tidied(db, send):
    assert send(answer(note="  \x00  ", issues=["unclear", "unclear"])).status_code == 200
    [row] = db.tables["ImageFeedback"]
    assert (row["note"], row["issues"]) == (None, ["unclear"])


def test_a_retry_stores_nothing_new(db, send):
    body = answer()
    assert send(body).status_code == 200
    assert send({**body, "rating": 5}).status_code == 200
    assert [r["rating"] for r in db.tables["ImageFeedback"]] == [2]


def test_another_account_cannot_reuse_an_id(db, send):
    body = answer()
    assert send(body).status_code == 200
    assert send(body, user="A002").status_code == 409
    assert [r["user_id"] for r in db.tables["ImageFeedback"]] == ["A001"]


def test_rating_again_adds_a_row(db, send):
    assert send(answer(rating=2)).status_code == 200
    assert send(answer(rating=4)).status_code == 200
    assert len(db.tables["ImageFeedback"]) == 2


@pytest.mark.parametrize("changes", [
    {"rating": 0}, {"rating": 6}, {"issues": ["too_green"]}, {"note": "x" * 201},
    {"code": "../etc"}, {"code": ""}, {"code": "a" * 33}, {"code": "A1\n"},
    {"client_feedback_id": "not-a-uuid"}, {"picture_kind": "photo"}, {"variant": "medium"},
    {"image_sha256": "abc"}, {"shown_px": -1}, {"image_version": 2**31},
])
def test_refused(db, send, changes):
    assert send(answer(**changes)).status_code == 422
    assert not db.tables.get("ImageFeedback")


@pytest.mark.parametrize("changes", [
    {"code": "D1A", "picture_kind": "category", "variant": "small"},
    {"code": "NO-SUCH_CODE"}, {"note": "ಉ" * 200}, {"rating": 5, "issues": []},
])
def test_accepted(db, send, changes):
    assert send(answer(**changes)).status_code == 200


def test_a_database_without_the_table_asks_the_app_to_try_later(use_db, send):
    use_db(FakeDB(broken={"ImageFeedback"}))
    assert send(answer()).status_code == 503


def test_deleting_a_participant_deletes_their_feedback(db, send):
    send(answer(), user="P001")
    send(answer(), user="A002")
    counts, _ = delete_participant_data(db, "P001", backup=False)
    assert counts["ImageFeedback"] == 1
    assert [r["user_id"] for r in db.tables["ImageFeedback"]] == ["A002"]


def stored(user="A001", day=1, **changes):
    return {**answer(**changes), "user_id": user, "created_at": f"2026-12-{day:02d}T10:00:00+00:00"}


def test_the_summary_counts_the_newest_answer_of_each_participant_worst_first():
    pictures = image_feedback.summarise([
        stored("A001", 1, rating=1, issues=["wrong_dish"], note="old"),
        stored("A001", 2, rating=3, issues=["unclear"], note=None),
        stored("A002", 1, rating=2, issues=["unclear", "other"], note="too dark"),
        stored("A001", 1, code="B1", rating=5, issues=[], note=None),
    ], {"A123": "Upma", "B1": "Idli"})
    assert [(p["code"], p["name"], p["ratings"], p["mean_rating"]) for p in pictures] == [
        ("A123", "Upma", 2, 2.5), ("B1", "Idli", 1, 5.0),
    ]
    assert pictures[0]["issues"] == {"unclear": 2, "other": 1}
    assert [n["note"] for n in pictures[0]["notes"]] == ["too dark"]


def test_each_file_shown_is_summarised_apart():
    pictures = image_feedback.summarise([
        stored(rating=1),
        stored(day=2, rating=5, image_sha256="cd" * 32),                # redrawn
        stored(day=3, rating=2, variant="small", image_sha256="ef" * 32),
        stored(day=4, rating=3, image_sha256=None, image_version=3),
        stored(day=5, rating=4, image_sha256=None, image_version=4),
    ], {})
    assert [(p["variant"], p["mean_rating"]) for p in pictures] == [
        ("large", 1.0), ("small", 2.0), ("large", 3.0), ("large", 4.0), ("large", 5.0),
    ]


@pytest.fixture
def read():
    client = TestClient(main.app, raise_server_exceptions=False, client=("image-feedback-admin", 50000))

    def get(path, role="admin"):
        main.app.dependency_overrides[get_current_user] = lambda: "boss@x.test"
        main.app.dependency_overrides[get_current_role] = lambda: role
        return client.get(f"{URL}/{path}")

    yield get
    main.app.dependency_overrides.clear()


@pytest.fixture
def answered(use_db):
    return use_db(FakeDB({
        "ImageFeedback": [
            stored(note="=HYPERLINK(1)"),
            stored("A002", 2, picture_kind="category", code="D1", variant="small", rating=4, note="ಉಪ್ಮಾ, ok"),
        ],
        "Recipe": [{"Recipe_Code": "A123", "Recipe_Name": "Upma"}],
    }))


def test_the_summary_is_for_admins(answered, read):
    for role in ("participant", "coordinator"):
        assert read("summary", role).status_code == 403
        assert read("export.csv", role).status_code == 403
    body = read("summary").json()
    assert (body["answers"], body["participants"]) == (2, 2)
    assert [(p["code"], p["name"]) for p in body["pictures"]] == [("A123", "Upma"), ("D1", None)]


def test_the_export_has_a_row_per_answer_and_disarms_formulas(answered, read):
    response = read("export.csv")
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8"))))
    assert [(r["user_id"], r["code"], r["name"], r["issues"]) for r in rows] == [
        ("A001", "A123", "Upma", "wrong_dish;other"), ("A002", "D1", "", "wrong_dish;other"),
    ]
    assert [r["note"] for r in rows] == ["'=HYPERLINK(1)", "ಉಪ್ಮಾ, ok"]
