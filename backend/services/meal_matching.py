"""Suggests study recipes for the dishes of a photo meal.

The phone names each dish (and offers other likely names) but never sees the
study's recipes. For each dish this returns the three study recipes whose names
are closest, for staff to pick from. It picks none itself: recipe_code stays
None, so the meal gets no tick and no figure changes until staff choose.
"""

import re
import time
from difflib import SequenceMatcher
from typing import Optional

from core.supabase import fetch_all_rows, get_supabase

# Stored with every match, so results from different mechanisms can be told apart.
METHOD: Optional[str] = "name-top3-v1"

TOP = 3
_MIN_SCORE = 0.35
_CACHE_SECONDS = 600
_cache: tuple[float, list[dict]] = (0.0, [])

# Spellings and words that mean the same thing in the recipe names.
_SAME = {
    "chapathi": "chapati", "chappathi": "chapati", "idly": "idli", "iddli": "idli",
    "sambhar": "sambar", "dosai": "dosa", "dose": "dosa", "yoghurt": "curd", "yogurt": "curd",
    "chawal": "rice", "subji": "sabzi", "subzi": "sabzi", "sabji": "sabzi", "parotta": "parota",
    "daal": "dal", "dhal": "dal", "kurma": "korma", "raita": "raitha", "puri": "poori",
    "bhaji": "bajji", "vadai": "vada", "uppuma": "upma", "uttappam": "uttapam",
}
_FILLER = {"with", "and", "or", "a", "of", "the", "in", "variant", "style", "plain", "hot"}
# A recipe naming one of these must not be offered for a dish that does not.
_MEAT = {"egg", "chicken", "mutton", "fish", "prawn", "meat", "beef", "pork", "crab", "lamb"}


def _words(name: str) -> list[str]:
    name = re.sub(r"\(variant \d+\)", " ", name.lower())
    words = []
    for word in re.findall(r"[a-z]+", name):
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        words.append(_SAME.get(word, word))
    return words


def _recipes() -> list[dict]:
    """Every recipe with its words worked out, re-read every ten minutes."""
    global _cache
    read_at, recipes = _cache
    if recipes and time.monotonic() - read_at < _CACHE_SECONDS:
        return recipes
    sb = get_supabase()
    rows = fetch_all_rows(lambda: sb.table("Recipe").select("Recipe_Code, Recipe_Name").order("Recipe_Code"))
    recipes = []
    for row in rows:
        words = _words(row.get("Recipe_Name") or "")
        if words:
            recipes.append({
                "recipe_code": row["Recipe_Code"],
                "recipe_name": row["Recipe_Name"],
                "words": set(words),
                "text": " ".join(words),
            })
    _cache = (time.monotonic(), recipes)
    return recipes


def _score(query: list[str], recipe: dict) -> float:
    """0 to 1: how much of the two names' words they share, then how alike the
    spelling is. Words that only say "plain" or "with" count for little."""
    wanted, have = set(query), recipe["words"]
    shared = wanted & have
    if not shared:
        return 0.0
    core_wanted, core_have = wanted - _FILLER or wanted, have - _FILLER or have
    core = core_wanted & core_have
    overlap = 2 * len(core) / (len(core_wanted) + len(core_have))
    spelling = SequenceMatcher(None, " ".join(query), recipe["text"]).ratio()
    score = 0.7 * overlap + 0.3 * spelling
    if (have & _MEAT) - wanted:
        score *= 0.3
    return score


def suggest(names: list[str], recipes: list[dict]) -> list[dict]:
    """The closest recipes to any of `names`, the first name counting most."""
    best: dict[str, tuple[float, dict]] = {}
    for rank, name in enumerate(names):
        query = _words(name or "")
        if not query:
            continue
        weight = 1.0 - 0.08 * rank
        for recipe in recipes:
            if not recipe["words"] & set(query):
                continue
            score = _score(query, recipe) * weight
            # Variants of one recipe share their words; offer only one of them.
            if score >= _MIN_SCORE and score > best.get(recipe["text"], (0.0, None))[0]:
                best[recipe["text"]] = (score, recipe)
    ranked = sorted(best.values(), key=lambda pair: (-pair[0], len(pair[1]["text"]), pair[1]["recipe_code"]))
    return [{"recipe_code": r["recipe_code"], "recipe_name": r["recipe_name"]} for _, r in ranked[:TOP]]


def match_dishes(dishes: list[dict]) -> Optional[list[dict]]:
    """dishes: the participant's items (item_id, name, unit, quantity, grams, ...),
    with "alternates", the model's other names, where the dish is still the model's.

    Return one dict per dish:
        {"item_id": str, "recipe_code": str | None, "confidence": float | None,
         "candidates": [{"recipe_code": str, "recipe_name": str}]}
    or None when there is nothing to suggest.
    """
    recipes = _recipes()
    matches = [
        {
            "item_id": dish["item_id"],
            "recipe_code": None,
            "confidence": None,
            "candidates": suggest([dish.get("name"), *(dish.get("alternates") or [])], recipes),
        }
        for dish in dishes
    ]
    return matches if any(m["candidates"] for m in matches) else None
