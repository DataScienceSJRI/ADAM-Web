"""/api/v2 photo upload and coordinator re-run, using the SODIET See reading."""

import json
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from core.auth import get_current_user
from core.roles import require_coordinator
from core.supabase import get_supabase
from models.schemas import DietRecallImageRequest, RecallImageResponse
from routers.recall import _reject_future_date
from see_reading.client import ReadingError
from see_reading.service import read_review_image
from services.recall_v2 import log_recall_image_v2

logger = logging.getLogger("backend.routers.v2_reading")

router = APIRouter()


@router.post("/recall/image", response_model=RecallImageResponse, tags=["recall"])
def recall_image_v2(body: DietRecallImageRequest, user_id: str = Depends(get_current_user)):
    """Same request and response as v1."""
    _reject_future_date(body.date)
    recall_id, review_id = log_recall_image_v2(
        user_id=user_id,
        plan_id=body.plan_id,
        meal_slot=body.meal_slot,
        image_url_pre=body.image_url_pre,
        image_url_post=body.image_url_post,
        note=body.note,
        date=body.date,
    )
    return RecallImageResponse(status="ok", recall_id=recall_id, review_id=review_id)


class IdentifyRequest(BaseModel):
    image: Literal["pre", "post"] = "pre"


@router.post("/feedback/reviews/{review_id}/identify", tags=["feedback"])
def identify_review_v2(
    review_id: str,
    body: IdentifyRequest,
    _user_id: str = Depends(get_current_user),
    _role: str = Depends(require_coordinator),
):
    """Re-read one photo now and return the updated review."""
    sb = get_supabase()
    found = sb.table("MealImageReview").select("*").eq("id", review_id).limit(1).execute().data
    if not found:
        raise HTTPException(status_code=404, detail="Review not found")
    image_url = found[0].get("pre_image_id" if body.image == "pre" else "post_image_id")
    if not image_url:
        raise HTTPException(status_code=400, detail=f"No {body.image}-meal image to identify")

    try:
        result = read_review_image(review_id, image_url, body.image)
    except ReadingError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception:
        logger.exception("Reading failed for review %s", review_id)
        raise HTTPException(status_code=500, detail="Food identification failed")

    field = "tracked_foods_by_ai" if body.image == "pre" else "tracked_foods_by_ai_post"
    updated = sb.table("MealImageReview").update({field: json.dumps(result)}).eq("id", review_id).execute()
    if not updated.data:
        raise HTTPException(status_code=500, detail="Update failed")
    return updated.data[0]
