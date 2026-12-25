"""Recipe search served from memory.

Each backend process holds a services.search_index.SearchIndex built from the
recipe tables, so a search costs a millisecond or two and no database request.
It is built in the background at startup and rebuilt every ten minutes; a
rebuild never blocks a search. Until the first build succeeds search() returns
None and the caller uses the database search instead.

RECIPE_SEARCH=database turns this off.
"""
import logging
import os
import threading
import time
from typing import Optional

from core.supabase import fetch_all_rows, get_supabase
from services.search_index import SearchIndex

logger = logging.getLogger("backend.recipe_search")

_REFRESH_SECONDS = 600
_RETRY_SECONDS = 60
_SLOTS = {"breakfast": "Breakfast", "lunch": "Lunch", "dinner": "Dinner", "snacks": "Snack"}


class _Loaded:
    def __init__(self, index: SearchIndex, excluded: set, slots: dict):
        self.index = index
        self.excluded = excluded
        self.slots = slots
        self.masks: dict = {}

    def mask(self, meal_slot: Optional[str], categories: Optional[list]):
        slot = (meal_slot or "").lower()
        slot = slot if slot in self.slots else None
        key = (slot, None if categories is None else frozenset(categories))
        if key not in self.masks:
            self.masks[key] = self.index.mask(
                codes=None if slot is None else self.slots[slot],
                categories=key[1],
                excluded=self.excluded,
            )
        return self.masks[key]


_loaded: Optional[_Loaded] = None
_next_load = None  # monotonic time; None until start() is called
_loading = threading.Lock()


def _read(sb, table: str, columns: str, key: str) -> list:
    return fetch_all_rows(lambda: sb.table(table).select(columns).order(key))


def build(sb) -> _Loaded:
    recipes = [
        (r["Recipe_Code"], r.get("Recipe_Name"), r.get("Recipe_Category"))
        for r in _read(sb, "Recipe", "Recipe_Code, Recipe_Name, Recipe_Category", "Recipe_Code")
    ]
    names = []
    slots: dict = {slot: set() for slot in _SLOTS}
    columns = 'Recipe_Code, "Alternate Names", Breakfast, Lunch, Dinner, Snack'
    for r in _read(sb, "RecipeTagging", columns, "Recipe_Code"):
        code = r["Recipe_Code"]
        names += [(code, n, "alternate") for n in (r.get("Alternate Names") or "").split("/")]
        for slot, column in _SLOTS.items():
            if str(r.get(column)) == "1":
                slots[slot].add(code)
    try:
        for r in _read(sb, "recipe_alternate_names", "recipe_code, source_title, names", "recipe_code"):
            names.append((r["recipe_code"], r.get("source_title"), "original"))
            names += [(r["recipe_code"], n, "alternate") for n in r.get("names") or []]
    except Exception as exc:
        logger.warning("recipe_alternate_names not readable, searching main names only: %s", exc)

    relevance = {}
    for r in _read(sb, "Recipe_order", 'Recipe_Code, "Relevance order"', "Recipe_Code"):
        try:
            relevance[r["Recipe_Code"]] = float(r.get("Relevance order"))
        except (TypeError, ValueError):
            pass
    # Known duplicates never appear in search, as in the recipe list.
    excluded = {
        r["Recipe_Code"]
        for r in fetch_all_rows(lambda: (
            sb.table("Rec_ADAM_yes_no").select("Recipe_Code").eq("ADAM_Recipes", 0).order("Recipe_Code")
        ))
    }
    return _Loaded(SearchIndex(recipes, names, relevance), excluded, slots)


def _load() -> None:
    global _loaded, _next_load
    try:
        started = time.monotonic()
        _loaded = build(get_supabase())
        _next_load = time.monotonic() + _REFRESH_SECONDS
        logger.info(
            "recipe search index: %d recipes, %d names, %.1fs",
            len(_loaded.index.codes), _loaded.index.n, time.monotonic() - started,
        )
    except Exception:
        _next_load = time.monotonic() + _RETRY_SECONDS
        logger.exception("recipe search index could not be built")
    finally:
        _loading.release()


def _load_in_background() -> None:
    if _loading.acquire(blocking=False):
        threading.Thread(target=_load, name="recipe-search-index", daemon=True).start()


def start() -> None:
    """Build the index without delaying startup."""
    global _next_load
    if os.getenv("RECIPE_SEARCH", "index") == "database":
        return
    _next_load = 0.0
    _load_in_background()


def search(term: str, meal_slot: Optional[str], categories: Optional[list],
           offset: int, limit: int) -> Optional[tuple]:
    """(total, rows) best first, or None while there is no index."""
    if _next_load is not None and time.monotonic() >= _next_load:
        _load_in_background()
    loaded = _loaded
    if loaded is None:
        return None
    total, hits = loaded.index.search(term, loaded.mask(meal_slot, categories), offset, limit)
    return total, [
        {"Recipe_Code": code, "Recipe_Name": name, "Recipe_Category": category, "matched_name": matched}
        for code, name, category, matched in hits
    ]
