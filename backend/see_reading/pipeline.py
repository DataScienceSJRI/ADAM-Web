"""Read a meal photo, match each item to a study recipe with food_id_agent's own
search and match steps, and return the PipelineOutput shape."""

import asyncio
import logging
import math
import uuid
from typing import Optional

from core.supabase import get_supabase
from food_id_agent.ads_client import ADSClient
from food_id_agent.orchestrator import _build_vlm_client
from food_id_agent.pipeline.phase2_search import search_candidates
from food_id_agent.pipeline.phase3_match import _to_candidate, run_phase3
from food_id_agent.schemas import FoodObject, MatchDecision
from see_reading.client import Reading
from see_reading.prompt import prompt_version
from services.food_id import _build_settings

logger = logging.getLogger("backend.see_reading.pipeline")

ENGINE = "sodiet_see"


def _food(index: int, item: dict) -> FoodObject:
    names = [item["name"], *(a["name"] for a in item["alternates"])]
    amount = f"{item['quantity']:g} {item['unit']}" if item["quantity"] and item["unit"] else "portion not judged"
    return FoodObject(
        id=f"food_{index}",
        description=item["name"],
        visual_context=amount,
        search_terms=list(dict.fromkeys(names)),
    )


async def _match(image: bytes, foods: list[FoodObject]) -> list[MatchDecision]:
    if not foods:
        return []
    settings = _build_settings()
    vlm = _build_vlm_client(settings)
    ads = ADSClient(base_url=settings.ads_base_url, username=settings.ads_username, password=settings.ads_password)
    try:
        pools = await search_candidates(ads, foods)
        return [
            await run_phase3(vlm, ads, image, food, [_to_candidate(r) for r in pools[food.id]])
            for food in foods
        ]
    finally:
        await ads.aclose()


def _portion_weights(codes: list[str]) -> dict[str, float]:
    """Recipe_Code -> "Portion weight (g)" (a text column) where it is usable."""
    if not codes:
        return {}
    rows = get_supabase().table("RecipeTagging").select("*").in_("Recipe_Code", codes).execute().data or []
    weights: dict[str, float] = {}
    for row in rows:
        try:
            weight = float(row.get("Portion weight (g)"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(weight) and weight > 0:
            weights[row["Recipe_Code"]] = weight
    return weights


def _quantity(food_id: str, item: dict, portion_weight: Optional[float]) -> Optional[dict]:
    """None without a portion weight: grams would otherwise be read as a count of
    the recipe's own unit (150 g as 150 katori)."""
    grams = item["grams"]
    if grams is None or portion_weight is None:
        return None
    confidence = item["confidence"]
    return {
        "food_id": food_id,
        "quantity_g": grams,
        "quantity_g_min": grams,
        "quantity_g_max": grams,
        "serving_multiplier": grams / portion_weight,
        # The model's confidence is about the name, so never "high" here.
        "quantity_confidence": "medium" if confidence is not None and confidence >= 0.75 else "low",
        "quantity_method": "vision_grams",
        "estimation_reasoning": "Portion judged from the photo by the reading model.",
    }


def build_output(image: bytes, reading: Reading) -> dict:
    items = reading.items or []
    foods = [_food(i, item) for i, item in enumerate(items, 1)]
    matches = asyncio.run(_match(image, foods))
    weights = _portion_weights([m.matched.recipe_code for m in matches if m.matched])

    results, flags = [], []
    if not items:
        flags.append("no food found in the photo")
    for food, item, match in zip(foods, items, matches):
        code = match.matched.recipe_code if match.matched else None
        quantity = _quantity(food.id, item, weights.get(code))
        if match.status == "unidentified":
            flags.append(f"{food.id}: unidentified, needs human review")
        if code and quantity is None:
            flags.append(f"{food.id}: no portion weight or grams, enter the quantity by hand")
        point = None
        if item["point_x"] is not None:
            point = {"x": item["point_x"], "y": item["point_y"]}
        results.append({
            "food_id": food.id,
            "match": match.model_dump(),
            "quantity": quantity,
            "name": item["name"],
            "confidence": item["confidence"],
            "point": point,
            "grams": item["grams"],
            "unit": item["unit"],
            "unit_quantity": item["quantity"],
            "nutrients_per_100g": {
                "kcal": item["kcal_100g"], "protein_g": item["protein_100g"],
                "carbs_g": item["carbs_100g"], "fat_g": item["fat_100g"],
            },
            "alternates": item["alternates"],
        })

    return {
        "analysis_id": uuid.uuid4().hex,
        "engine": ENGINE,
        "model": reading.model,
        "prompt_version": prompt_version(),
        "foods": results,
        "plate_context": {
            "container_type": None, "estimated_diameter_cm": None,
            "reference_objects": [], "fill_level_pct": None,
        },
        "flags": flags,
    }
