"""Which portions a swap gets, and how to tell a participant why it cannot be done.

A quantity here is a proportion of the recipe's own portion (0.5 is half of it).
What participants read is that proportion times the Portion, in the recipe's unit.
"""

import itertools
from dataclasses import dataclass
from typing import Iterable, Optional

from services.amounts import WHOLE_NUMBER_UNITS, round_quantity_for_unit

VALID_QUANTITIES: list[float] = [0.5, 1.0, 1.5, 2.0]   # portions a swap tries
TOLERANCE = 0.20     # a swap may go this far over what it replaces
GL_FLOOR = 1.0       # ...and always by this much, so a near-zero meal can still be swapped
KCAL_FLOOR = 50.0
MAX_DISHES = 6       # every portion mix is tried: 4 to the power of the dishes
_ROUNDING = 1e-9

MESSAGES = {
    "unknown_dish": "That dish is not in the food list.",
    "no_meal": "There is no planned meal here to swap.",
    "original_not_found": "The dish you are replacing is no longer in this meal. Refresh and try again.",
    "outside_food": "An eating-out dish cannot be swapped.",
    "too_many_dishes": f"Pick up to {MAX_DISHES} dishes at a time.",
    "save_failed": "The swap could not be saved, so your meal has not changed. Please try again.",
}


@dataclass(frozen=True)
class Dish:
    code: str
    name: str
    category: str
    unit: str
    portion: Optional[float]     # how much of `unit` one full portion is
    gl: float                    # of one full portion
    kcal: float                  # of one full portion
    weight_g: Optional[float] = None
    has_energy: bool = True      # False when `kcal` is a stand-in

    def amount(self, quantity: float) -> float:
        return round(quantity * self.portion, 2) if self.portion else quantity


@dataclass(frozen=True)
class Budget:
    """The GL and energy of the dishes being replaced."""
    gl: float = 0.0
    kcal: float = 0.0

    @property
    def gl_limit(self) -> float:
        return self.gl + max(GL_FLOOR, self.gl * TOLERANCE)

    @property
    def kcal_limit(self) -> float:
        return self.kcal + max(KCAL_FLOOR, self.kcal * TOLERANCE)

    def __add__(self, other: "Budget") -> "Budget":
        return Budget(self.gl + other.gl, self.kcal + other.kcal)


def totals(dishes: list[Dish], quantities) -> tuple[float, float]:
    """(GL, kcal) of the dishes at these quantities."""
    return (
        sum(d.gl * q for d, q in zip(dishes, quantities)),
        sum(d.kcal * q for d, q in zip(dishes, quantities)),
    )


def over_limits(dishes: list[Dish], quantities, budget: Budget) -> list[str]:
    """Which limits these quantities break, in words a participant reads."""
    gl, kcal = totals(dishes, quantities)
    over = []
    if kcal > budget.kcal_limit + _ROUNDING:
        over.append("calorie")
    if gl > budget.gl_limit + _ROUNDING:
        over.append("blood sugar load")
    return over


def distance(dishes: list[Dish], quantities, budget: Budget) -> float:
    """How far the quantities are from what is being replaced; 0 is a match."""
    gl, kcal = totals(dishes, quantities)
    return (
        abs(kcal - budget.kcal) / max(budget.kcal, KCAL_FLOOR)
        + abs(gl - budget.gl) / max(budget.gl, GL_FLOOR)
    )


def quantities_for(dish: Dish) -> list[float]:
    """The proportions a swap may give a dish: half a portion to two, each moved
    to an amount the planner would recommend. So never under half a unit
    (a spoon measure is a whole spoon), and in half steps."""
    portion = dish.portion or 1.0
    step = 1.0 if dish.unit.strip().lower() in WHOLE_NUMBER_UNITS else 0.5
    amounts = {
        max(step, round_quantity_for_unit(q * portion, dish.unit)) for q in VALID_QUANTITIES
    }
    return [amount / portion for amount in sorted(amounts)]


def smallest_portions(dishes: list[Dish]) -> list[float]:
    return [quantities_for(d)[0] for d in dishes]


def choose_portions(dishes: list[Dish], budget: Budget) -> Optional[list[float]]:
    """The quantities closest to what is being replaced, in calories and load,
    without going over either limit. None when even the smallest are over."""
    if not dishes or over_limits(dishes, smallest_portions(dishes), budget):
        return None
    fits = (
        list(q) for q in itertools.product(*(quantities_for(d) for d in dishes))
        if not over_limits(dishes, q, budget)
    )
    return min(fits, key=lambda q: (distance(dishes, q, budget), totals(dishes, q)))


# ─── Words ────────────────────────────────────────────────────────────────────

def _join(items: Iterable[str]) -> str:
    items = list(items)
    if len(items) < 2:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


_SIZE_UNITS = {"regular", "medium", "large", "small"}


def amount_text(dish: Dish, quantity: float) -> str:
    """"0.5 cup of Rice", "2 pieces of Idli", "1 medium serving of Dosa"."""
    amount = dish.amount(quantity)
    unit = dish.unit.strip().lower()
    if unit == "number":
        unit = "piece"
    elif unit in _SIZE_UNITS:
        unit += " serving"
    if amount > 1:
        if unit.endswith(("ch", "sh", "ss", "x")):
            unit += "es"
        elif not unit.endswith("s"):
            unit += "s"
    return f"{amount:g} {unit} of {dish.name}"


def combination_text(dishes: list[Dish], quantities) -> str:
    return _join(amount_text(d, q) for d, q in zip(dishes, quantities))


def over_budget_message(dishes: list[Dish], budget: Budget) -> str:
    smallest = smallest_portions(dishes)
    what = " and ".join(over_limits(dishes, smallest, budget))
    start = "Even the smallest portions" if len(dishes) > 1 else "Even the smallest portion"
    return (
        f"{start}, {combination_text(dishes, smallest)}, will still exceed "
        f"your {what} budget for this meal."
    )


def diet_message(names: list[str], diet_type: str) -> str:
    many = len(names) > 1
    subject = _join(names)
    if diet_type in ("veg", "vegan"):
        diet = "vegan" if diet_type == "vegan" else "vegetarian"
        return f"{subject} {'are' if many else 'is'} not vegetarian. Your diet is set to {diet}."
    has = "have" if many else "has"
    if diet_type in ("egg", "ovo-veg"):
        return f"{subject} {has} meat or fish. Your diet is set to vegetarian with eggs."
    if diet_type != "non-veg":
        return "Your diet setting could not be read, so this cannot be checked. Please update your food preferences."
    return f"{subject} {has} a kind of meat or fish that you did not choose for your diet."


def allergy_message(names: list[str]) -> str:
    return f"{_join(names)} {'contain' if len(names) > 1 else 'contains'} something you are allergic to."


def already_in_meal_message(names: list[str]) -> str:
    return f"{_join(names)} {'are' if len(names) > 1 else 'is'} already in this meal."
