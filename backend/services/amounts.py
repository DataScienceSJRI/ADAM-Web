"""How much of a recipe may be recommended, for the planner and for swaps alike."""

WHOLE_NUMBER_UNITS = {"teaspoon", "tablespoon", "tsp", "tbsp"}


def round_quantity_for_unit(value: float, unit) -> float:
    """
    Snap a raw recipe quantity to the appropriate step for its unit:
      - Teaspoon / Tablespoon (incl. "Tsp"/"Tbsp" spellings in RecipeTagging.
        Description): nearest whole number, unbounded (e.g. 4.6 -> 5) — half/
        quarter spoons aren't a natural real-world serving.
      - Everything else (Cup, Number, etc.): nearest 0.5 step, unbounded
        (e.g. 3.3 -> 3.5), floored at 0.5 so a selected dish is never rounded
        down to zero.

    Previously this snapped to the nearest of a fixed [0.5, 1.0, 1.5, 2.0]
    list (VALID_QUANTITIES) regardless of the recipe's own reference
    Portion. That's the right approach where VALID_QUANTITIES is used as a
    *proportion* multiplier of a recipe's own serving (see
    services/replacement.py's swap/replacement flow) — but here `value` is
    already an *absolute* quantity (Portion * Serving), so a fixed absolute
    ceiling of 2.0 silently capped any recipe whose reference Portion is
    itself >= 2 (e.g. most roti/dosa recipes are "2 Number" or "3 Number" =
    1 serving) at a single reference serving or less, no matter how high
    the LP's continuous Serving wanted to scale it (e.g. week 1 taper's up
    to 2.5x Main bound was completely wasted on those recipes). Rounding to
    the nearest unbounded 0.5 step instead lets quantities scale properly
    with the recipe's own portion size.
    """
    if str(unit or "").strip().lower() in WHOLE_NUMBER_UNITS:
        return float(round(value))
    return max(0.5, round(value / 0.5) * 0.5)
