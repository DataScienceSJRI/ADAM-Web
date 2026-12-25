import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from core.auth import get_current_user
from core.roles import (
    can_manage, ensure_can_manage, participant_statuses, require_coordinator, recruiter_name, staff_names,
)
from core.supabase import get_supabase
from services import photo_meals

logger = logging.getLogger("backend.routers.feedback")
router = APIRouter(prefix="/feedback", tags=["feedback"])


def _participant_email(user_id: str) -> str:
    """Participants are created with email {participant_id}@adam.participant."""
    return f"{user_id}@adam.participant"


def _write_review_log(*, sb, review: dict, review_id: str, coordinator_id: str,
                      action: str, human_corrected: str | None, reviewed_at: str,
                      meal_slot: str | None = None) -> None:
    """Append a row to FoodReviewLog whenever a review is approved or rejected."""
    import json

    # Parse stored AI JSON; skip sentinel values
    raw_ai = review.get("tracked_foods_by_ai")
    ai_json: dict | None = None
    if raw_ai and raw_ai not in ("__processing__", "__failed__"):
        try:
            ai_json = json.loads(raw_ai)
        except Exception:
            ai_json = None

    diet_recall_id = review.get("diet_recall_id")
    if meal_slot is None and diet_recall_id:
        try:
            rc = sb.table("DietRecall").select("meal_slot").eq("ID", diet_recall_id).limit(1).execute()
            if rc.data:
                meal_slot = rc.data[0].get("meal_slot")
        except Exception:
            pass

    # human_corrected may be None for a reject — fall back to previously stored value
    corrected = human_corrected if human_corrected is not None else review.get("reviewed_foods_by_human")

    try:
        sb.table("FoodReviewLog").insert({
            "review_id": review_id,
            "diet_recall_id": diet_recall_id,
            "participant_id": review.get("user_id"),
            "coordinator_id": coordinator_id,
            "meal_slot": meal_slot,
            "pre_image_url": review.get("pre_image_id"),
            "post_image_url": review.get("post_image_id"),
            "ai_identified_foods": ai_json,
            "human_corrected_foods": corrected,
            "review_action": action,
            "reviewed_at": reviewed_at,
        }).execute()
    except Exception:
        # Non-fatal — don't fail the approve/reject if logging fails
        logger.exception("Failed to write FoodReviewLog for review %s", review_id)


def _notify_participant_review_result(sb, review: dict, action: str, meal_slot: str | None = None) -> None:
    """Push a notification to the participant once a coordinator approves
    or rejects their meal-photo review."""
    try:
        from services.push import send_push

        diet_recall_id = review.get("diet_recall_id")
        if meal_slot is None and diet_recall_id:
            rc = sb.table("DietRecall").select("meal_slot").eq("ID", diet_recall_id).limit(1).execute()
            if rc.data:
                meal_slot = rc.data[0].get("meal_slot")
        label = (meal_slot or "meal").capitalize()

        if action == "approve":
            title, body_text, event = "Meal log approved", f"Your {label} log has been reviewed and confirmed.", "review_approved"
        elif action == "no_food":
            title, body_text, event = "Meal log reviewed", f"No food was found in your {label} photo, so it counts as 0 kcal.", "review_approved"
        else:
            title, body_text, event = "Meal log needs resubmission", f"Your {label} photo needs to be retaken and resubmitted.", "review_rejected"

        send_push(
            user_id=review["user_id"],
            title=title,
            body=body_text,
            data={"type": event, "review_id": review.get("id"), "diet_recall_id": diet_recall_id},
        )
    except Exception:
        logger.exception("Failed to send review-result push for review %s", review.get("id"))


def _score_approved_meal(sb, recall_id: str) -> None:
    """The WhatsApp feedback that approve_review_diet_recall triggers for other meals."""
    try:
        from services.whatsapp_feedback import handle_diet_recall_entry

        row = sb.table("DietRecall").select("user_id, meal_slot, Date").eq("ID", recall_id).limit(1).execute().data
        if row and row[0].get("meal_slot") and row[0].get("Date"):
            handle_diet_recall_entry(row[0]["user_id"], row[0]["meal_slot"], row[0]["Date"][:10])
    except Exception:
        logger.exception("WhatsApp feedback scoring failed for meal %s", recall_id)


@router.get("/reviews")
def list_reviews(
    days: int = Query(30, ge=1, le=365),
    participant_user_id: Optional[str] = Query(
        None, description="Scope to exactly this participant instead of the whole cohort"
    ),
    summary_only: bool = Query(
        False, description="Skip fetching full review rows -- just participant_id/display_name/pending_count"
    ),
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Return MealImageReview entries grouped by participant.

    Only includes reviews that are either pending or created within the last
    `days` days.

    participant_user_id / summary_only exist because the default (whole
    cohort, full review rows including embedded AI results) was being
    fetched in full on every /dashboard/feedback page load just to render
    a sidebar list and pick a default selection, and again by Diet Logs
    just to look up one participant's review status -- neither needed
    every OTHER participant's full review payload. summary_only serves the
    sidebar-list case (cheap, no review bodies at all); participant_user_id
    serves "I only need one participant's full reviews" (Diet Logs, and
    Feedback's on-demand fetch when switching the selected participant).
    """
    sb = get_supabase()

    if participant_user_id:
        # Scoped to exactly one participant -- verify ownership first,
        # same pattern as routers/plan.py's generate_plan target_user_id check.
        target = (
            sb.table("UserRoles")
            .select("user_id, participant_id, display_name, coordinator_id")
            .eq("user_id", participant_user_id).eq("role", "participant")
            .limit(1).execute().data
        )
        if not target:
            raise HTTPException(status_code=404, detail="Participant not found")
        if role == "coordinator" and not str(target[0].get("participant_id") or "").upper().startswith("A"):
            raise HTTPException(status_code=403, detail="Not your participant")
        participants = target
    else:
        q = sb.table("UserRoles").select("user_id, participant_id, display_name, coordinator_id").eq("role", "participant")
        if role == "coordinator":
            q = q.ilike("participant_id", "A%")
        participants = (q.execute().data) or []

    if not participants:
        return []

    names = staff_names(sb)
    statuses = participant_statuses(sb)

    def _study_fields(p: dict) -> dict:
        return {
            "recruited_by": recruiter_name(names, p.get("coordinator_id")),
            "status": (statuses.get(p["user_id"]) or {}).get("status") or "active",
            "can_manage": can_manage(role, user_id, p.get("coordinator_id")),
        }

    # Build lookup map keyed by BOTH participant_id ("P001") and email ("P001@adam.participant")
    # because MealImageReview.user_id is set from get_current_user() which returns JWT email
    participant_map: dict = {}
    lookup_ids: list = []
    for p in participants:
        pid = p["user_id"]  # "P001"
        email = _participant_email(pid)
        participant_map[pid] = p
        participant_map[email] = p
        lookup_ids.extend([pid, email])

    if summary_only:
        # Lightweight: selects only the columns needed to group rows into
        # occasions (pre+post pairs share one "meal", exactly matching the
        # frontend's own groupReviews()/groupStatus() in feedback-client.tsx)
        # and count total/reviewed/pending per participant for the sidebar's
        # progress bar -- excludes the heavy AI-result JSON blobs
        # (tracked_foods_by_ai, tracked_foods_by_ai_post, consumption_result)
        # that made the cohort-wide payload large in the first place.
        # meal_slot is NOT a column on MealImageReview itself -- same as the
        # full-fetch branch below, it only exists on DietRecall and has to
        # be joined in via diet_recall_id. Only needed here for the rare
        # fallback occasion-key case (no diet_recall_id at all); skipped
        # entirely when every row has one, which is the normal case.
        light_rows = (
            sb.table("MealImageReview")
            .select("user_id, diet_recall_id, review_status, created_at")
            .in_("user_id", lookup_ids)
            .execute().data
        ) or []

        meal_slot_map: dict = {}
        recall_ids = [r["diet_recall_id"] for r in light_rows if r.get("diet_recall_id")]
        if recall_ids:
            for i in range(0, len(recall_ids), 100):
                batch = recall_ids[i:i + 100]
                recall_data = (
                    sb.table("DietRecall").select("ID, meal_slot").in_("ID", batch).execute().data
                ) or []
                meal_slot_map.update({r["ID"]: r.get("meal_slot") for r in recall_data})

        # canonical participant user_id -> occasion key -> whether any row
        # in that occasion is still pending (mirrors groupStatus: an
        # occasion counts as "pending" if EITHER its pre or post row is).
        occasions: dict[str, dict[str, bool]] = {}
        for r in light_rows:
            row_uid = r.get("user_id") or ""
            p = participant_map.get(row_uid) or participant_map.get(row_uid.split("@")[0])
            if not p:
                continue
            canonical = p["user_id"]
            date_key = str(r.get("created_at") or "")[:10]
            slot_key = str(meal_slot_map.get(r.get("diet_recall_id")) or "").lower()
            # Same fallback key shape as groupReviews() -- including using
            # the RAW row user_id (not the canonical one) to match exactly.
            occasion_key = r.get("diet_recall_id") or f"{date_key}_{slot_key}_{row_uid}"
            bucket = occasions.setdefault(canonical, {})
            bucket[occasion_key] = bucket.get(occasion_key, False) or (r.get("review_status") == "pending")

        return [
            {
                "user_id": p["user_id"],
                "participant_id": p.get("participant_id"),
                "display_name": p.get("display_name"),
                **_study_fields(p),
                "pending_count": sum(1 for is_pending in occasions.get(p["user_id"], {}).values() if is_pending),
                "total_count": len(occasions.get(p["user_id"], {})),
                "reviewed_count": sum(1 for is_pending in occasions.get(p["user_id"], {}).values() if not is_pending),
            }
            for p in sorted(participants, key=lambda p: not can_manage(role, user_id, p.get("coordinator_id")))
        ]

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    pending_reviews = (
        sb.table("MealImageReview")
        .select("*")
        .in_("user_id", lookup_ids)
        .eq("review_status", "pending")
        .order("created_at", desc=True)
        .execute()
        .data
    ) or []
    recent_reviews = (
        sb.table("MealImageReview")
        .select("*")
        .in_("user_id", lookup_ids)
        .gte("created_at", cutoff)
        .order("created_at", desc=True)
        .execute()
        .data
    ) or []
    seen_ids: set = set()
    reviews: list = []
    for r in pending_reviews + recent_reviews:
        if r["id"] in seen_ids:
            continue
        seen_ids.add(r["id"])
        reviews.append(r)

    # Enrich with meal_slot from DietRecall
    recall_ids = [r["diet_recall_id"] for r in reviews if r.get("diet_recall_id")]
    if recall_ids:
        meal_slot_map: dict = {}
        for i in range(0, len(recall_ids), 100):
            batch = recall_ids[i:i + 100]
            recall_data = (
                sb.table("DietRecall").select("ID, meal_slot").in_("ID", batch).execute().data
            ) or []
            meal_slot_map.update({r["ID"]: r.get("meal_slot") for r in recall_data})
        for r in reviews:
            r["meal_slot"] = meal_slot_map.get(r.get("diet_recall_id"))

    # Group by canonical participant_id
    grouped: dict = {}
    for r in reviews:
        uid = r["user_id"]
        p = participant_map.get(uid) or participant_map.get(uid.split("@")[0])
        if not p:
            continue
        canonical = p["user_id"]  # "P001"
        if canonical not in grouped:
            grouped[canonical] = {
                "user_id": canonical,
                "participant_id": p.get("participant_id"),
                "display_name": p.get("display_name"),
                **_study_fields(p),
                "pending_count": 0,
                "reviews": [],
            }
        grouped[canonical]["reviews"].append(r)
        if r.get("review_status") == "pending":
            grouped[canonical]["pending_count"] += 1

    return sorted(grouped.values(), key=lambda g: not g["can_manage"])


@router.get("/reviews/{review_id}")
def get_review(
    review_id: str,
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Fetch a single MealImageReview by ID (used for polling job status)."""
    sb = get_supabase()
    resp = sb.table("MealImageReview").select("*").eq("id", review_id).limit(1).execute()
    if not resp.data:
        raise HTTPException(status_code=404, detail="Review not found")
    return resp.data[0]


@router.delete("/reviews/{review_id}", status_code=204)
def delete_review(
    review_id: str,
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Delete a MealImageReview row — used by the coordinator to clean up a
    duplicate meal-photo submission. Only removes this table's row; the
    matching DietRecall entry (if any) is deleted separately via
    DELETE /recall/coordinator/{recall_id}. A meal read on the phone takes all
    its rows with it."""
    sb = get_supabase()
    found = sb.table("MealImageReview").select("diet_recall_id, user_id").eq("id", review_id).limit(1).execute().data
    if found:
        ensure_can_manage(sb, role, user_id, found[0].get("user_id"))
    if found and photo_meals.find(found[0].get("diet_recall_id"), sb):
        photo_meals.discard(found[0]["diet_recall_id"], "deleted")
    resp = sb.table("MealImageReview").delete().eq("id", review_id).execute()
    if not resp.data:
        raise HTTPException(status_code=404, detail="Review not found")


class ReviewUpdateRequest(BaseModel):
    action: str  # "approve" | "reject" | "no_food" | "analyse" | "identify" | "check_consumption"
    reviewed_foods_by_human: Optional[str] = None
    vlm_backend: Optional[str] = None  # "openai" | "ollama" — only used with action="identify"
    image: Literal["pre", "post"] = "pre"  # only used with action="identify"


@router.patch("/reviews/{review_id}")
def update_review(
    review_id: str,
    body: ReviewUpdateRequest,
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Approve, reject, or trigger AI analysis for a meal image review."""
    sb = get_supabase()

    resp = sb.table("MealImageReview").select("*").eq("id", review_id).limit(1).execute()
    if not resp.data:
        raise HTTPException(status_code=404, detail="Review not found")
    review = resp.data[0]
    ensure_can_manage(sb, role, user_id, review.get("user_id"))
    meal = photo_meals.find(review.get("diet_recall_id"), sb)

    if meal and body.action in ("analyse", "identify", "check_consumption"):
        raise HTTPException(status_code=409, detail="This meal was read on the phone; it cannot be re-run")

    if body.action == "analyse":
        from services.ai_review import analyse_meal_images
        analysis = analyse_meal_images(
            pre_url=review.get("pre_image_id"),
            post_url=review.get("post_image_id"),
        )
        update: dict = {"tracked_foods_by_ai": analysis}

    elif body.action == "identify":
        target_field = "tracked_foods_by_ai" if body.image == "pre" else "tracked_foods_by_ai_post"
        image_url = review.get("pre_image_id" if body.image == "pre" else "post_image_id")
        if not image_url:
            raise HTTPException(status_code=400, detail=f"No {body.image}-meal image to identify")
        backend = body.vlm_backend or os.environ.get("VLM_BACKEND", "ollama")
        if backend not in ("openai", "ollama"):
            raise HTTPException(status_code=400, detail="vlm_backend must be 'openai' or 'ollama'")
        if backend == "openai":
            # OpenAI is fast (~15 s) — run synchronously so the result returns immediately.
            try:
                import json
                from services.food_id import identify_image_from_url_sync
                result = identify_image_from_url_sync(image_url, vlm_backend="openai")
                update = {target_field: json.dumps(result)}
            except RuntimeError as exc:
                raise HTTPException(status_code=503, detail=str(exc))
            except Exception:
                logger.exception("Food identification (OpenAI) failed for review %s", review_id)
                raise HTTPException(status_code=500, detail="Food identification failed")
        else:
            # Ollama is slow (~5 min) — enqueue and return immediately with processing sentinel.
            try:
                from services.food_id_worker import (
                    PROCESSING_SENTINEL,
                    enqueue_food_id_job,
                    enqueue_food_id_job_post,
                )
                enqueue = enqueue_food_id_job if body.image == "pre" else enqueue_food_id_job_post
                enqueue(review_id, image_url, vlm_backend=backend)
                update = {target_field: PROCESSING_SENTINEL}
            except Exception:
                logger.exception("Failed to enqueue food ID job for review %s", review_id)
                raise HTTPException(status_code=500, detail="Failed to queue food identification job")

    elif body.action == "check_consumption":
        from services.recall import compute_consumption
        merged = compute_consumption(review.get("tracked_foods_by_ai"), review.get("tracked_foods_by_ai_post"))
        if merged is None:
            raise HTTPException(
                status_code=400,
                detail="Both pre-meal and post-meal identification must complete before checking consumption.",
            )
        import json
        update = {"consumption_result": json.dumps(merged)}

    elif body.action in ("approve", "reject", "no_food"):
        if review.get("review_status") in ("approved", "rejected"):
            raise HTTPException(status_code=409, detail=f"Review already {review['review_status']}")
        if meal and body.action == "reject":
            raise HTTPException(
                status_code=400,
                detail="A meal read on the phone cannot be rejected. Pick a recipe for each dish, or mark it No food.",
            )
        if not meal and body.action == "no_food":
            raise HTTPException(status_code=400, detail="No food is only for meals read on the phone.")

        now_iso = datetime.now(timezone.utc).isoformat()
        update = {
            "review_status": "rejected" if body.action == "reject" else "approved",
            "reviewed_by": user_id,
            "reviewed_at": now_iso,
        }
        if body.reviewed_foods_by_human is not None and body.action != "no_food":
            update["reviewed_foods_by_human"] = body.reviewed_foods_by_human

        from services.recall import approve_review_diet_recall, reject_review_diet_recall, resolve_confirmed_foods

        diet_recall_id = review.get("diet_recall_id")
        meal_slot = None
        if diet_recall_id:
            rc = sb.table("DietRecall").select("meal_slot").eq("ID", diet_recall_id).limit(1).execute()
            if rc.data:
                meal_slot = rc.data[0].get("meal_slot")

        if meal:
            try:
                if body.action == "approve":
                    photo_meals.verify(meal["recall_id"], body.reviewed_foods_by_human, user_id)
                else:
                    photo_meals.mark_no_food(meal["recall_id"], user_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            except photo_meals.MealClosed:
                raise HTTPException(status_code=409, detail="This meal was rejected or deleted")
            if body.action == "approve":
                _score_approved_meal(sb, meal["recall_id"])
        elif body.action == "approve":
            confirmed_foods = resolve_confirmed_foods(
                body.reviewed_foods_by_human,
                review.get("tracked_foods_by_ai"),
                review.get("tracked_foods_by_ai_post"),
                review.get("consumption_result"),
            )
            if not confirmed_foods:
                raise HTTPException(
                    status_code=400,
                    detail="No confirmed foods to approve — run food identification or select foods before approving.",
                )
            approve_review_diet_recall(review["diet_recall_id"], confirmed_foods)
        else:
            reject_review_diet_recall(review["diet_recall_id"])

        _notify_participant_review_result(sb, review, body.action, meal_slot=meal_slot)

        _write_review_log(
            sb=sb,
            review=review,
            review_id=review_id,
            coordinator_id=user_id,
            action=body.action,
            human_corrected=body.reviewed_foods_by_human,
            meal_slot=meal_slot,
            reviewed_at=now_iso,
        )

    else:
        raise HTTPException(
            status_code=400,
            detail="action must be 'approve', 'reject', 'analyse', 'identify', or 'check_consumption'",
        )

    updated = sb.table("MealImageReview").update(update).eq("id", review_id).execute()
    if not updated.data:
        raise HTTPException(status_code=500, detail="Update failed")
    return updated.data[0]
