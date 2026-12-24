"""USD per 1M tokens, from see_flt's price table (read 2026-12-07). An estimate
from the provider's token counts, not a bill. An unknown model costs None."""

import re
from typing import Optional

PRICES = {
    "gpt-6-luna": {"input": 0.10, "cached": 0.01, "output": 0.50},
    "gpt-6.1-terra": {"input": 1.00, "cached": 0.05, "output": 5.00},
    "gpt-5.4-mini": {"input": 0.75, "cached": 0.075, "output": 4.50},
    "gpt-4o": {"input": 2.50, "cached": 1.25, "output": 10.00},
}

# A dated or numbered snapshot of a listed model: -2026-11-01, -20261101, -001.
_SNAPSHOT = re.compile(r"\d{4}-\d{2}-\d{2}|\d{8}|\d{3}")


def price_for(model: Optional[str]) -> Optional[dict]:
    if model is None:
        return None
    if model in PRICES:
        return PRICES[model]
    for key, price in PRICES.items():
        # Never a bare prefix: gpt-4o-mini is not gpt-4o.
        if model.startswith(f"{key}-") and _SNAPSHOT.fullmatch(model[len(key) + 1 :]):
            return price
    return None


def cost_usd(model: Optional[str], prompt: Optional[int], cached: Optional[int], completion: Optional[int]) -> Optional[float]:
    price = price_for(model)
    if price is None or prompt is None or completion is None:
        return None
    cached = min(max(cached or 0, 0), prompt)
    usd = ((prompt - cached) * price["input"] + cached * price["cached"] + completion * price["output"]) / 1e6
    return round(usd, 8)
