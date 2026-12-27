"""Participants' ratings of the dish and category pictures."""
import logging

from fastapi import APIRouter, Depends, HTTPException
from postgrest.exceptions import APIError

from core.auth import get_current_user
from core.supabase import get_supabase
from models.schemas import ImageFeedbackRequest

router = APIRouter()

logger = logging.getLogger("backend.routers.image_feedback")

_TABLE = "ImageFeedback"
_DUPLICATE = "23505"
_NOT_SAVED = "Could not save the feedback. The database may need the latest update."


@router.post("/image-feedback", tags=["image-feedback"])
def add_image_feedback(body: ImageFeedbackRequest, user_id: str = Depends(get_current_user)):
    """One answer about one picture. Sending the same client_feedback_id again
    stores nothing new, so the app can retry."""
    sb = get_supabase()
    row = {**body.model_dump(mode="json"), "user_id": user_id}
    try:
        sb.table(_TABLE).insert(row).execute()
    except APIError as exc:
        if exc.code != _DUPLICATE:
            logger.exception("Could not save picture feedback from %s", user_id)
            raise HTTPException(status_code=503, detail=_NOT_SAVED)
        stored = (
            sb.table(_TABLE).select("user_id")
            .eq("client_feedback_id", row["client_feedback_id"]).limit(1).execute().data
        )
        if not stored or stored[0]["user_id"] != user_id:
            raise HTTPException(status_code=409, detail="That feedback id belongs to another account.")
    return {"status": "ok"}
