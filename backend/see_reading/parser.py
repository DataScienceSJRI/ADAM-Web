"""Port of see_flt supabase/functions/_shared/parser.ts.

Rules: clamp point and confidence to [0,1]; drop items with an empty name; cap
at 8 items and 4 alternates; grams_per_unit is grams / quantity. A missing or
invalid number stays None: never 0 and never 100 g.
"""

import json
import math
import re
from typing import Any, Optional

MAX_ITEMS = 8
MAX_ALTERNATES = 4

_NUMERIC = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", re.ASCII)
_FENCE = re.compile(r"```(?:json)?\s*([\s\S]*?)```")


class _Warnings:
    any = False


def _text(v: Any) -> Optional[str]:
    if not isinstance(v, str):
        return None
    return v.strip() or None


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, str):
        v = v.strip()
        if not _NUMERIC.fullmatch(v):
            return None
    elif not isinstance(v, (int, float)):
        return None
    try:
        d = float(v)
    except OverflowError:
        return None
    return d if math.isfinite(d) else None


def _clamp01(v: Optional[float], w: _Warnings) -> Optional[float]:
    if v is None or 0 <= v <= 1:
        return v
    w.any = True
    return 0.0 if v < 0 else 1.0


def _nutrients(raw: Any, w: _Warnings) -> dict:
    def field(key: str) -> Optional[float]:
        v = _num(raw.get(key)) if isinstance(raw, dict) else None
        if v is not None and v < 0:
            w.any = True
            return None
        return v

    return {k: field(k) for k in ("kcal", "protein_g", "carbs_g", "fat_g")}


def _alternate(raw: Any, w: _Warnings) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    name = _text(raw.get("name"))
    if name is None:
        w.any = True
        return None
    gpu = _num(raw.get("grams_per_unit"))
    return {
        **_gi(raw),
        "name": name,
        "unit": _text(raw.get("unit")),
        "grams_per_unit": gpu if gpu is not None and gpu > 0 else None,
        "nutrients_per_100g": _nutrients(raw.get("nutrients_per_100g"), w),
    }


def _gi(raw: dict) -> dict:
    """ADAM's addition to the see_flt schema. Present only if the reply has it."""
    if "gi" not in raw:
        return {}
    gi = _num(raw.get("gi"))
    return {"gi": gi if gi is not None and 0 <= gi <= 120 else None}


def parse_item(raw: Any) -> Optional[dict]:
    """One item of a reading, or None if it has no name."""
    return _item(raw, _Warnings())


def _item(raw: Any, w: _Warnings) -> Optional[dict]:
    name = _text(raw.get("name")) if isinstance(raw, dict) else None
    if name is None:
        w.any = True
        return None

    confidence = _clamp01(_num(raw.get("confidence")), w)
    point = raw.get("point") if isinstance(raw.get("point"), dict) else None
    x = _clamp01(_num(point.get("x")), w) if point else None
    y = _clamp01(_num(point.get("y")), w) if point else None
    has_point = x is not None and y is not None  # one coordinate is not a point

    portion = raw.get("portion") if isinstance(raw.get("portion"), dict) else {}
    unit = _text(portion.get("unit"))
    quantity = _num(portion.get("quantity"))
    grams = _num(portion.get("grams"))

    out_quantity = out_grams = out_gpu = None
    unreliable = False
    if grams is not None and grams > 0:
        out_grams = grams
        if quantity is not None and quantity > 0:
            out_quantity, out_gpu = quantity, grams / quantity
        else:
            # A quantity we cannot use but real grams: the portion is plain grams.
            unit, out_quantity, out_gpu = "g", grams, 1.0
    else:
        unreliable = True
        out_quantity = quantity if quantity is not None and quantity > 0 else None

    n = _nutrients(raw.get("nutrients_per_100g"), w)

    alternates: list[dict] = []
    for a in raw.get("alternates") if isinstance(raw.get("alternates"), list) else []:
        if len(alternates) == MAX_ALTERNATES:
            w.any = True
            break
        alt = _alternate(a, w)
        if alt:
            alternates.append(alt)

    return {
        **_gi(raw),
        "name": name,
        "confidence": confidence,
        "point_x": x if has_point else None,
        "point_y": y if has_point else None,
        "unit": unit,
        "quantity": out_quantity,
        "grams": out_grams,
        "grams_per_unit": out_gpu,
        "kcal_100g": n["kcal"],
        "protein_100g": n["protein_g"],
        "carbs_100g": n["carbs_g"],
        "fat_100g": n["fat_g"],
        "alternates": alternates,
        "portion_unreliable": unreliable,
    }


def _reject_constant(value: str):
    raise ValueError(value)


def _decode(s: str) -> Any:
    try:
        return json.loads(s, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return None


def _extract_json(content: str) -> Optional[dict]:
    """Strict JSON first; then a code fence; then the outermost {...}."""
    trimmed = content.strip()
    candidates = [trimmed]
    fenced = _FENCE.search(trimmed)
    if fenced:
        candidates.append(fenced.group(1).strip())
    start, end = trimmed.find("{"), trimmed.rfind("}")
    if start >= 0 and end > start:
        candidates.append(trimmed[start : end + 1])
    for candidate in candidates:
        value = _decode(candidate)
        if isinstance(value, dict):
            return value
    return None


def parse_reading(content: str) -> dict:
    """Return {"status": "ok" | "no_food" | "partial" | "bad_json", "items": [...]}."""
    root = _extract_json(content)
    if root is None or not isinstance(root.get("items"), list):
        return {"status": "bad_json", "items": []}

    w = _Warnings()
    raw_items = root["items"]
    flagged_no_food = root.get("no_food") is True

    items: list[dict] = []
    for raw in raw_items:
        if len(items) == MAX_ITEMS:
            w.any = True
            break
        item = _item(raw, w)
        if item:
            items.append(item)

    if not items:
        status = "no_food" if flagged_no_food or not raw_items else "bad_json"
        return {"status": status, "items": items}
    if flagged_no_food:
        w.any = True  # items win over the flag
    return {"status": "partial" if w.any else "ok", "items": items}
