"""The unsearched recipe list reports how many recipes there are."""

from routers import recipes


class _Query:
    """Behaves as the pinned Supabase client does: a HEAD reply loses its count."""

    def __init__(self, rows):
        self.rows, self.head, self.window = rows, False, None

    def select(self, *_args, head=False, **_kwargs):
        self.head = head
        return self

    def limit(self, n):
        self.window = (0, n - 1)
        return self

    def range(self, first, last):
        self.window = (first, last)
        return self

    def execute(self):
        data = self.rows[self.window[0]: self.window[1] + 1] if self.window else self.rows
        self.data, self.count = ([], 0) if self.head else (data, len(self.rows))
        return self


def test_the_total_and_next_page_are_reported(monkeypatch):
    rows = [{"Recipe_Code": f"R{i}", "Recipe_Name": f"Dish {i}", "Recipe_Category": "C"} for i in range(45)]

    class _Client:
        def table(self, _name):
            return _Query(rows)

    monkeypatch.setattr(recipes, "_resolve_allowed_codes", lambda *_args: None)
    monkeypatch.setattr(recipes, "_excluded_duplicate_codes", lambda *_args: set())
    page = recipes._search_and_paginate(_Client(), None, None, 1, 20)
    assert (page["total"], page["total_pages"], page["has_next"]) == (45, 3, True)
    assert len(next(v for v in page.values() if isinstance(v, list))) == 20
