"""api/v2 recipe facts: one full portion, and null where a figure is unknown."""

import pytest
from fastapi import HTTPException

from routers import v2_app

_TABLES = {
    "Recipe": [
        {"Recipe_Code": "R1", "Recipe_Category": "D1A", "Energy_ENERC_KJ": 418.4,
         "Protein_PROTCNT_g": 7, "Carbohydrate_g": 12, "TotalFat_FATCE_g": 0},
        {"Recipe_Code": "NOGI", "Recipe_Category": "Z9Z", "Energy_ENERC_KJ": None,
         "Protein_PROTCNT_g": None, "Carbohydrate_g": 12, "TotalFat_FATCE_g": None},
    ],
    "SubCategory_foods_GI_GL": [{"Code": "D1A", "GI_Avg": "35"}],
}


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, column, value):
        return _Query([r for r in self.rows if r.get(column) == value])

    def execute(self):
        self.data = self.rows
        return self


class _Client:
    def table(self, name):
        return _Query(_TABLES[name])


@pytest.fixture(autouse=True)
def _client(monkeypatch):
    monkeypatch.setattr(v2_app, "get_supabase", _Client)


def test_figures_for_one_portion():
    assert v2_app.get_recipe_nutrition("R1", _user_id="u") == {
        "recipe_code": "R1", "short_name": None, "energy_kcal": 100.0, "protein_g": 7.0,
        "carbs_g": 12.0, "fat_g": 0.0, "gl": 4.2,
    }


def test_unknown_figures_are_null_and_gl_has_no_default():
    reply = v2_app.get_recipe_nutrition("NOGI", _user_id="u")
    assert [reply[k] for k in ("energy_kcal", "protein_g", "fat_g", "gl")] == [None] * 4


def test_unknown_recipe_is_404():
    with pytest.raises(HTTPException) as error:
        v2_app.get_recipe_nutrition("NONE", _user_id="u")
    assert error.value.status_code == 404
