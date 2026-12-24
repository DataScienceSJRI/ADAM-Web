"""kcal per minute of an activity, worked out for the person asking."""
import pytest

from services import activity


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def eq(self, key, value):
        return _Query([r for r in self.rows if r.get(key) == value])

    def select(self, *_args):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, count):
        return _Query(self.rows[:count])

    def execute(self):
        return type("Response", (), {"data": self.rows})


def _options(monkeypatch, profile=None, logged_kg=None):
    tables = {
        # Made-up ratios; the study's values are not kept in this repository.
        "physical_activities": [
            {"id": "1", "pa_name": "Both", "energy_per_min": 0.0, "par_male": 4.0, "par_female": 3.0},
            {"id": "2", "pa_name": "Men only", "energy_per_min": 0.0, "par_male": 5.0, "par_female": None},
        ],
        "BE_Basic_Details": [{"user_id": "U", **profile}] if profile else [],
        "user_weight_log": [{"user_id": "U", "weight_kg": logged_kg}] if logged_kg else [],
    }
    db = type("DB", (), {"table": lambda self, name: _Query(tables[name])})()
    monkeypatch.setattr(activity, "get_supabase", lambda: db)
    return {o["pa_name"]: o["energy_per_min"] for o in activity.activity_options("U")}


def test_resting_energy_by_sex_and_age():
    assert activity.resting_kcal_per_min(28, "Male", 65) == pytest.approx((15.1 * 65 + 692.2) * 0.90 / 1440)
    assert activity.resting_kcal_per_min(30, "Female", 60) == pytest.approx((8.1 * 60 + 845.6) * 0.91 / 1440)
    assert activity.resting_kcal_per_min(60, "Male", 70) == pytest.approx((11.7 * 70 + 587.7) * 0.90 / 1440)
    assert activity.resting_kcal_per_min(17, "Male", 60) is None
    assert activity.resting_kcal_per_min(40, "Other", 60) is None


def test_each_person_gets_their_own_figure(monkeypatch):
    man = _options(monkeypatch, {"Age": 28, "Gender": "male", "Weight": 65})
    assert man == {"Both": 4.18, "Men only": 5.23}
    woman = _options(monkeypatch, {"Age": 28, "Gender": "Female", "Weight": 65})
    assert woman == {"Both": 2.75, "Men only": 0.0}  # no ratio for her sex: left as stored


def test_the_latest_logged_weight_is_used(monkeypatch):
    profile = {"Age": 28, "Gender": "Male", "Weight": 65}
    assert _options(monkeypatch, profile, logged_kg=90)["Both"] == 5.13


def test_no_profile_leaves_the_stored_figure(monkeypatch):
    assert _options(monkeypatch) == {"Both": 0.0, "Men only": 0.0}
