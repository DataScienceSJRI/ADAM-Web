"""Recipe short names: served by v2, null when missing, and not added to v1."""
import pytest
from fastapi import HTTPException

from routers import recipes, v2_app
from scripts import import_short_names

_TABLES = {"Recipe": [
    {"Recipe_Code": "R1", "Recipe_Name": "Ginger chutney with chana dal", "Short_Name": "Chutney"},
    {"Recipe_Code": "R2", "Recipe_Name": "Tomato bath", "Short_Name": None},
]}


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, column, value):
        return _Query([r for r in self.rows if r.get(column) == value])

    def in_(self, column, values):
        return _Query([r for r in self.rows if r.get(column) in values])

    def execute(self):
        self.data = [dict(r) for r in self.rows]
        return self


class _Client:
    def table(self, name):
        return _Query(_TABLES.get(name, []))


class _Unavailable:
    def table(self, name):
        raise RuntimeError(f"{name} is unavailable")


@pytest.fixture
def db(monkeypatch):
    fake = _Client()
    monkeypatch.setattr(v2_app, "get_supabase", lambda: fake)
    monkeypatch.setattr(recipes, "get_supabase", lambda: fake)
    return fake


def test_lookup_leaves_out_codes_without_a_short_name(db):
    assert v2_app.get_short_names(codes=["R1, R2", "NOPE"], _user_id="u") == {"short_names": {"R1": "Chutney"}}


def test_lookup_refuses_too_many_codes(db):
    with pytest.raises(HTTPException) as refused:
        v2_app.get_short_names(codes=[f"R{i}" for i in range(501)], _user_id="u")
    assert refused.value.status_code == 400


def test_list_rows_carry_the_short_name_beside_the_full_name(db):
    page = {"recipes": [dict(r) for r in _TABLES["Recipe"]]}
    rows = v2_app._with_facts(db, page)["recipes"]
    assert [(r["recipe_name"], r["short_name"]) for r in rows] == [
        ("Ginger chutney with chana dal", "Chutney"), ("Tomato bath", None),
    ]


def test_a_database_without_the_column_gives_none(monkeypatch):
    monkeypatch.setattr(v2_app, "get_supabase", _Unavailable)
    assert v2_app.get_short_names(codes=["R1"], _user_id="u") == {"short_names": {}}


def test_v1_recipe_detail_keeps_its_shape(db):
    assert "Short_Name" not in recipes.get_recipe("R1", user_id="u")


def test_import_skips_blank_names(tmp_path):
    path = tmp_path / "names.csv"
    path.write_text("recipe_code,full_name,short_name\nR1,x,Chutney\nR2,y, \n", encoding="utf-8")
    assert list(import_short_names.rows(path)) == [("R1", "Chutney")]
