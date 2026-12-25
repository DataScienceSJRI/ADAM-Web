"""api/v2 recipe categories: the tree, and filtering the lists by it."""

from routers import v2_app

_TABLES = {
    "MainCategory": [{"Code": "D1", "Category": "Curries"}, {"Code": "E1", "Category": "Rice"}],
    "SubCategory": [
        {"Code": "D1A", "SubCategory": "Single veg", "MainCategoryCode": "D1"},
        {"Code": "D1B", "SubCategory": "Mixed veg", "MainCategoryCode": "D1"},
        {"Code": "E1A", "SubCategory": "Seasoned", "MainCategoryCode": "E1"},
    ],
    "Recipe": [
        {"Recipe_Code": "R1", "Recipe_Category": "D1A"},
        {"Recipe_Code": "R2", "Recipe_Category": "D1A"},
        {"Recipe_Code": "R3", "Recipe_Category": "D1B"},
        {"Recipe_Code": "DUP", "Recipe_Category": "E1A"},
    ],
    "Recipe_order": [{"Recipe_Code": "R2", "Relevance order": "1"}, {"Recipe_Code": "R3", "Relevance order": None}],
}


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def range(self, first, last):
        return _Query(self.rows[first: last + 1])

    def eq(self, column, value):
        return _Query([r for r in self.rows if r.get(column) == value])

    def execute(self):
        self.data = self.rows
        return self


class _Client:
    def table(self, name):
        return _Query(_TABLES[name])


def test_tree_counts_without_duplicates_and_picks_a_sample(monkeypatch):
    monkeypatch.setattr(v2_app, "get_supabase", _Client)
    monkeypatch.setattr(v2_app.recipes_v1, "_excluded_duplicate_codes", lambda _sb: {"DUP"})

    categories = v2_app.get_recipe_categories(_user_id="u")["categories"]

    assert [c["code"] for c in categories] == ["D1"]  # E1 holds only a duplicate
    assert (categories[0]["name"], categories[0]["count"], categories[0]["sample_recipe_code"]) == ("Curries", 3, "R2")
    assert [(s["code"], s["count"], s["sample_recipe_code"]) for s in categories[0]["subcategories"]] == [
        ("D1A", 2, "R2"), ("D1B", 1, "R3"),
    ]


def test_a_main_code_means_all_its_subcategories():
    assert v2_app._category_codes(_Client(), "d1") == ["D1A", "D1B"]
    assert v2_app._category_codes(_Client(), "D1A") == ["D1A"]
    assert v2_app._category_codes(_Client(), None) is None
