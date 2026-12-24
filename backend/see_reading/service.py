"""Run one reading for a MealImageReview and record it in MealImageReading."""

import logging

import httpx

from core.supabase import get_supabase
from see_reading.client import Reading, ReadingError, model_name, read_meal
from see_reading.image import prepare_for_model
from see_reading.pipeline import build_output
from see_reading.prices import cost_usd
from see_reading.prompt import prompt_version

logger = logging.getLogger("backend.see_reading.service")


def _record(review_id: str, image: str, reading: Reading) -> None:
    """Insert only. A failure here must not lose the reading itself."""
    try:
        get_supabase().table("MealImageReading").insert({
            "review_id": review_id,
            "image": image,
            "model": reading.model,
            "prompt_version": prompt_version(),
            "prompt_tokens": reading.prompt_tokens,
            "cached_tokens": reading.cached_tokens,
            "completion_tokens": reading.completion_tokens,
            "cost_usd": cost_usd(reading.model, reading.prompt_tokens, reading.cached_tokens, reading.completion_tokens),
            "latency_ms": reading.latency_ms,
            "raw_reply": reading.raw_reply,
            "parsed_items": reading.items,
            "error": reading.error,
        }).execute()
    except Exception:
        logger.exception("Could not record the reading for review %s", review_id)


def read_review_image(review_id: str, image_url: str, image: str) -> dict:
    """Read the "pre" or "post" photo and return the PipelineOutput dict."""
    reading = Reading(model=model_name())
    try:
        resp = httpx.get(image_url, timeout=60.0)
        resp.raise_for_status()
        jpeg = prepare_for_model(resp.content)
        reading = read_meal(jpeg)
        return build_output(jpeg, reading)
    except ReadingError as exc:
        reading = exc.reading
        raise
    except Exception as exc:
        reading.error = reading.error or type(exc).__name__
        raise
    finally:
        _record(review_id, image, reading)
