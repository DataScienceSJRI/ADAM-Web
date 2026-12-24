"""Matches the dishes of a photo meal to study recipes.

The mechanism is not decided yet, so match_dishes returns None: no meal gets the
first tick, its DietRecall rows carry the phone's own numbers, and study staff
pick the recipes in the dashboard. To add the mechanism, replace match_dishes;
nothing else changes. It runs after the request has been answered, and the photo
is not passed to it.
"""

from typing import Optional

# Stored with every match, so results from different mechanisms can be told apart.
METHOD: Optional[str] = None


def match_dishes(dishes: list[dict]) -> Optional[list[dict]]:
    """dishes: the participant's items (item_id, name, unit, quantity, grams, ...).

    Return one dict per dish:
        {"item_id": str, "recipe_code": str | None, "confidence": float | None,
         "candidates": [{"recipe_code": str, "recipe_name": str}]}
    or None while there is no mechanism.
    """
    return None
