"""Tests for services/portion_profile.py. The answers table is faked and every
participant here is made up. No LP model run."""
from types import SimpleNamespace

import pytest

import core.supabase
from services.portion_profile import (
    classify_portion_class,
    get_taper_overrides_for_week,
    get_user_portion_answers,
    get_user_portion_class,
    PORTION_1_BOUNDS,
    PORTION_2_BOUNDS,
)


def _row(user_id, pieces, cups, created_at="2026-01-01T00:00:00"):
    counts = {name: pieces for name in ("dosa", "idli", "chapati", "roti")}
    bowls = {name: cups for name in (
        "rice_cups", "millet_rice_cups", "khichdi_cups", "pongal_cups",
        "upma_cups", "dal_sambar_curry_cups", "vegetable_side_dish_cups")}
    return {"user_id": user_id, "created_at": created_at, **counts, **bowls}


ROWS = [
    _row("TEST_ALPHA", 2, "1 cup"),
    _row("TEST_BRAVO\n", 4, "2 cups"),
    _row("TEST_CHARLIE", 4, "2 cups", created_at="2026-01-01T00:00:00"),
    _row("TEST_CHARLIE", 2, "1 cup", created_at="2026-02-01T00:00:00"),
]


@pytest.fixture(autouse=True)
def answers_table(monkeypatch):
    query = SimpleNamespace(execute=lambda: SimpleNamespace(data=ROWS))
    client = SimpleNamespace(table=lambda name: SimpleNamespace(select=lambda *_: query))
    monkeypatch.setattr(core.supabase, "get_supabase", lambda: client)


def test_get_user_portion_answers_known_user():
    answers = get_user_portion_answers("TEST_ALPHA")
    assert answers["Dosa (number)"] == 2
    assert answers["Dal/Sambar/Curry (cups)"] == "1 cup"


def test_get_user_portion_answers_strips_whitespace_in_stored_user_id():
    # Stored ids have been seen with a stray trailing newline.
    assert get_user_portion_answers("TEST_BRAVO") is not None


def test_get_user_portion_answers_unknown_user():
    assert get_user_portion_answers("NOT_A_REAL_USER") is None


def test_get_user_portion_answers_when_the_table_cannot_be_read(monkeypatch):
    def broken():
        raise OSError("no database")

    monkeypatch.setattr(core.supabase, "get_supabase", broken)
    assert get_user_portion_answers("TEST_ALPHA") is None


def test_get_user_portion_class_unknown_user_defaults_to_portion_1():
    # No answers on file -> fall back to the original calendar-only taper
    # (week1 most generous -> week2 moderate -> week3+ default), not an
    # assumption-free "no taper needed".
    assert get_user_portion_class("NOT_A_REAL_USER") == "Portion 1"


def test_get_user_portion_class_from_the_latest_answers():
    assert get_user_portion_class("TEST_ALPHA") == "Portion 3"
    assert get_user_portion_class("TEST_BRAVO") == "Portion 1"
    assert get_user_portion_class("TEST_CHARLIE") == "Portion 3"


def test_bucket_to_value_accepts_live_form_not_eaten_phrasing():
    # Regression test (2026-09-09): the live onboarding form's actual copy is "Do not usually eat", not the
    # "Do not eat" bucket key this module originally guessed from the docx
    # -- classify_portion_class must not raise on it.
    answers = {
        "Dosa (number)": 2, "Idli (number)": 4, "Chapati (number)": 3, "Roti (number)": 3,
        "Rice (cups)": "1 1/2 cups", "Millet rice (cups)": "1 cup",
        "Khichdi (cups)": "1 1/2 cups", "Pongal (cups)": "Do not usually eat",
        "Upma (cups)": "1 1/2 cups", "Dal/Sambar/Curry (cups)": "1 1/2 cups",
        "Vegetable side dish (cups)": "1/2 cup",
    }
    assert classify_portion_class(answers) == "Portion 2"


def test_classify_portion_class_all_target_amounts_is_portion_3():
    answers = {
        "Dosa (number)": 2, "Idli (number)": 2, "Chapati (number)": 2, "Roti (number)": 2,
        "Rice (cups)": "1 cup", "Millet rice (cups)": "1 cup", "Khichdi (cups)": "1 cup",
        "Pongal (cups)": "1 cup", "Upma (cups)": "1 cup",
        "Dal/Sambar/Curry (cups)": "1 cup", "Vegetable side dish (cups)": "1 cup",
    }
    assert classify_portion_class(answers) == "Portion 3"


def test_classify_portion_class_large_portions_is_portion_1():
    answers = {
        "Dosa (number)": 4, "Idli (number)": 5, "Chapati (number)": 4, "Roti (number)": 4,
        "Rice (cups)": "More than 2 cups", "Millet rice (cups)": "2 cups",
        "Khichdi (cups)": "2 cups", "Pongal (cups)": "2 cups", "Upma (cups)": "2 cups",
        "Dal/Sambar/Curry (cups)": "2+ cups", "Vegetable side dish (cups)": "2+ cups",
    }
    assert classify_portion_class(answers) == "Portion 1"


def test_classify_portion_class_ignores_categories_not_eaten():
    # "Do not eat" for rice must not be treated as ratio 0 (which would
    # pull the average toward Portion 3) -- it should be excluded entirely.
    answers = {
        "Dosa (number)": 2, "Idli (number)": 2, "Chapati (number)": 2, "Roti (number)": 2,
        "Rice (cups)": "Do not eat", "Millet rice (cups)": "1 cup", "Khichdi (cups)": "1 cup",
        "Pongal (cups)": "1 cup", "Upma (cups)": "1 cup",
        "Dal/Sambar/Curry (cups)": "1 cup", "Vegetable side dish (cups)": "1 cup",
    }
    assert classify_portion_class(answers) == "Portion 3"


def test_get_taper_overrides_for_week_portion_3_never_tapers():
    assert get_taper_overrides_for_week("Portion 3", 1) == {}
    assert get_taper_overrides_for_week("Portion 3", 2) == {}
    assert get_taper_overrides_for_week("Portion 3", 3) == {}


def test_get_taper_overrides_for_week_portion_2_tapers_weeks_1_and_2_only():
    assert get_taper_overrides_for_week("Portion 2", 1) == PORTION_2_BOUNDS
    assert get_taper_overrides_for_week("Portion 2", 2) == PORTION_2_BOUNDS
    assert get_taper_overrides_for_week("Portion 2", 3) == {}


def test_get_taper_overrides_for_week_portion_1_steps_down_by_week():
    assert get_taper_overrides_for_week("Portion 1", 1) == PORTION_1_BOUNDS
    assert get_taper_overrides_for_week("Portion 1", 2) == PORTION_2_BOUNDS
    assert get_taper_overrides_for_week("Portion 1", 3) == {}
