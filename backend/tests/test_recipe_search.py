"""The in-memory recipe search, and the endpoint code that uses it."""

from routers import recipes as recipes_v1
from routers import v2_app
from services import recipe_search
from services.search_index import SearchIndex, fold

_RECIPES = [
    ("IDLI", "Idli", "A"),
    ("RIDLI", "Rava idli", "A"),
    ("CURD", "Curd rice", "B"),
    ("LEMON", "Lemon rice", "B"),
    ("UPMA", "Veg rava upma", "C"),
    ("CHICKEN", "Chicken curry", "D"),
    ("USDA1", "Steamed dumpling", "A"),
    ("COPY", "Curd rice copy", "B"),
    ("PANEER", "Paneer tikka", "E"),
    ("FILLED", "Dosa with mixed masala", "E"),
    ("MASALA", "Karnataka style masala dosa", "E"),
]
_NAMES = [
    ("CURD", "Thayir Sadam", "alternate"),
    ("LEMON", "Nimbu Chawal", "alternate"),
    ("UPMA", "Khara Bath", "alternate"),
    ("USDA1", "Idli", "alternate"),
    ("GONE", "Nimbu Chawal", "alternate"),  # not a recipe
]
_INDEX = SearchIndex(_RECIPES, _NAMES)


def _codes(query, **kwargs):
    return [row[0] for row in _INDEX.search(query, **kwargs)[1]]


def test_spelling_variants_fold_together():
    for a, b in [("idly", "idli"), ("Sambhar", "sambar"), ("biriyani", "biryani"), ("dosai", "dosa"),
                 ("Omelette", "omelet"), ("Idli Recipe", "idli")]:
        assert fold(a) == fold(b), (a, b)


def test_the_title_wins_over_another_recipes_alternate_name():
    assert _codes("idly") == ["IDLI", "RIDLI", "USDA1"]


def test_an_alternate_name_finds_the_recipe_and_is_returned():
    total, rows = _INDEX.search("thayir sadam")
    assert total == 1 and rows[0] == ("CURD", "Curd rice", "B", "Thayir Sadam")


def test_no_alternate_name_when_the_title_explains_the_match():
    assert all(row[3] is None for row in _INDEX.search("curd rice")[1])


def test_typos_partial_words_word_order_and_joined_words():
    for query in ["chiken curry", "chick", "curry chicken", "chickencurry", "chicken cury"]:
        assert _codes(query)[0] == "CHICKEN", query
    assert _codes("kharabath") == ["UPMA"]
    assert _codes("nimbu chaw") == ["LEMON"]


def test_one_letter_matches_only_titles():
    assert _codes("n") == []  # "Nimbu Chawal" is not a title
    assert "LEMON" in _codes("l")


def test_nothing_for_nonsense_or_empty():
    for query in ["zzqxv", "", "!!", "x" * 500]:
        assert _INDEX.search(query) == (0, [])


def test_filters_and_pages():
    allowed = _INDEX.mask(categories={"B"}, excluded={"COPY"})
    assert set(_codes("rice", allowed=allowed)) == {"CURD", "LEMON"}
    total, rows = _INDEX.search("rice", allowed=allowed, offset=1, limit=1)
    assert total == 2 and len(rows) == 1


def test_the_endpoint_code_serves_from_the_index_without_the_database(monkeypatch):
    loaded = recipe_search._Loaded(_INDEX, {"COPY"}, {"breakfast": {"LEMON"}, "lunch": set(), "dinner": set(), "snacks": set()})
    monkeypatch.setattr(recipe_search, "_loaded", loaded)

    page = recipes_v1._search_and_paginate(None, "nimbu chawal", None, 1, 20)
    assert page["total"] == 1 and page["recipes"][0]["matched_name"] == "Nimbu Chawal"

    page = recipes_v1._search_and_paginate(None, "rice", "breakfast", 1, 20)
    assert [r["Recipe_Code"] for r in page["recipes"]] == ["LEMON"]

    monkeypatch.setattr(v2_app, "recipe_facts", lambda _sb, _codes: {})
    page = v2_app._with_facts(None, recipes_v1._search_and_paginate(None, "thayir sadam", None, 1, 20))
    assert page["recipes"][0]["recipe_name"] == "Curd rice"
    assert page["recipes"][0]["matched_name"] == "Thayir Sadam"


def test_beginnings_of_words_as_spelled_and_common_misspellings():
    for query in ["pane", "panee", "panir", "panner"]:
        assert _codes(query) == ["PANEER"], query
    assert fold("chiken") == fold("chicken")


def test_words_together_and_in_order_rank_first():
    assert _codes("masala dosa") == ["MASALA", "FILLED"]


def test_recipes_matching_only_some_words_follow_the_full_matches():
    assert _codes("chicken curry") == ["CHICKEN"]
    assert _codes("lemon curry")[:1] in (["LEMON"], ["CHICKEN"])
    assert set(_codes("lemon curry")) == {"LEMON", "CHICKEN"}
    assert _codes("lemon rice")[0] == "LEMON" and len(_codes("lemon rice")) > 1


def test_two_words_known_as_one_do_not_match_loosely():
    index = SearchIndex(
        [("UPMA", "Rava upma", "C"), ("GOURD", "Karate batate curry", "C")],
        [("UPMA", "Khara Bath", "alternate"), ("UPMA", "Kharabath", "alternate")],
    )
    for query in ["khara bath", "kharabath"]:
        assert [row[0] for row in index.search(query)[1]] == ["UPMA"], query
