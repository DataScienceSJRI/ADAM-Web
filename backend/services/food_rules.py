"""What a participant must never be offered: diet words and allergies.

Shared by plan generation (services/data_loader.py) and swaps
(services/replacement.py), so the two cannot drift apart.

Where a rule has to guess, it leaves the dish out: a dish wrongly left out
costs some variety, a dish wrongly offered can cost a reaction.
"""
from __future__ import annotations

import json


class FilterError(RuntimeError):
    """A diet, allergy or dislike filter could not be applied.

    Raised instead of carrying on unfiltered: no plan is better than a plan
    nobody checked.
    """


def allergy_codes_in(rows) -> set[str]:
    """The allergy food codes saved in these onboarding rows' health_details."""
    codes: set[str] = set()
    for details in rows:
        if isinstance(details, str):
            try:
                details = json.loads(details)
            except ValueError as exc:
                raise FilterError("The saved health details cannot be read, so allergies cannot be checked.") from exc
        if isinstance(details, dict):
            codes.update(str(c).strip() for c in (details.get("allergy_food_codes") or []) if c is not None)
    return {c for c in codes if c}
