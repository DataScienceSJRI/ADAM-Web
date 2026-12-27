"""Picture feedback: what is accepted, who it is filed under, safe retries, and
removal with the participant."""
import uuid

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

import main
from core.auth import get_current_user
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
