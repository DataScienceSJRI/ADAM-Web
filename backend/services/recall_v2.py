"""Photo logging for /api/v2: the same rows as services.recall.log_recall_image,
read by the SODIET See engine instead. log_recall_image is deliberately copied,
not edited, so v1 stays exactly as it is."""

import logging
import uuid
from datetime import date as date_type, datetime, timezone
from typing import Optional

from core.supabase import get_supabase
from models.schemas import MealSlot
from services.food_id_worker import PROCESSING_SENTINEL
from services.see_reading_worker import enqueue_reading_job

logger = logging.getLogger("backend.services.recall_v2")

_FIELDS = {"pre": "tracked_foods_by_ai", "post": "tracked_foods_by_ai_post"}


def _enqueue(sb, review_id: str, image_url: str, image: str) -> None:
    try:
        sb.table("MealImageReview").update({_FIELDS[image]: PROCESSING_SENTINEL}).eq("id", review_id).execute()
        enqueue_reading_job(review_id, image_url, image)
    except Exception:
        logger.warning("Could not enqueue %s-meal reading for review %s", image, review_id)


def log_recall_image_v2(
    user_id: str,
    plan_id: str,
    meal_slot: MealSlot,
    image_url_pre: Optional[str],
    image_url_post: Optional[str],
    note: Optional[str] = None,
    date: Optional[str] = None,
) -> tuple[str, str]:
    sb = get_supabase()
    now = datetime.now(timezone.utc)
    today = date or str(date_type.today())

    # A post-only upload patches that day's pre-only row rather than adding one.
    if image_url_post and not image_url_pre:
        existing = (
            sb.table("DietRecall")
            .select("ID")
            .eq("user_id", user_id)
            .eq("meal_slot", meal_slot.value)
            .eq("Date", today)
            .is_("image_url_post", "null")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
            .data
        )
        if existing:
            recall_id = existing[0]["ID"]
            patch = {"image_url_post": image_url_post}
            sb.table("DietRecall").update(patch).eq("ID", recall_id).execute()
            sb.table("DietRecallBuffer").update(patch).eq("ID", recall_id).execute()
            review = (
                sb.table("MealImageReview")
                .select("id, review_status")
                .eq("diet_recall_id", recall_id)
                .limit(1)
                .execute()
                .data
            )
            if review:
                review_id = review[0]["id"]
                post_patch: dict = {"post_image_id": image_url_post}
                if note is not None:
                    post_patch["participant_note"] = note
                sb.table("MealImageReview").update(post_patch).eq("id", review_id).execute()
                if review[0].get("review_status") == "pending":
                    _enqueue(sb, review_id, image_url_post, "post")
                return recall_id, review_id

    recall_id = str(uuid.uuid4())
    review_id = str(uuid.uuid4())
    placeholder = {
        "ID": recall_id,
        "user_id": user_id,
        "Date": today,
        "Time": now.strftime("%H:%M:%S"),
        "created_at": now.isoformat(),
        "plan_id": plan_id,
        "meal_slot": meal_slot.value,
        "image_url_pre": image_url_pre,
        "image_url_post": image_url_post,
    }
    sb.table("DietRecall").insert({**placeholder, "Food_Name": "Pending", "notes": "pending_review"}).execute()
    sb.table("DietRecallBuffer").insert({**placeholder, "status": "pending"}).execute()
    sb.table("MealImageReview").insert({
        "id": review_id,
        "user_id": user_id,
        "diet_recall_id": recall_id,
        "pre_image_id": image_url_pre,
        "post_image_id": image_url_post,
        "review_status": "pending",
        "created_at": now.isoformat(),
        "participant_note": note,
    }).execute()

    if image_url_pre:
        _enqueue(sb, review_id, image_url_pre, "pre")
    if image_url_post:
        _enqueue(sb, review_id, image_url_post, "post")
    return recall_id, review_id
