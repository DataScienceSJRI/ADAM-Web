import logging
from datetime import date as date_type, datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from concurrent.futures import ThreadPoolExecutor
from core.auth import get_current_user
from core.roles import (
    can_manage, ensure_can_manage, participant_statuses, recruiter_name, require_coordinator, staff_names,
)
from core.supabase import get_supabase, fetch_all_rows
from models.schemas import (
    DietRecallImageRequest,
    DietRecallLogRequest,
    DietRecallUpdateRequest,
    IdentifiedFood,
    ImageIdentifyResponse,
    MealSlot,
    RecallHistoryItem,
    RecallHistoryResponse,
    RecallImageResponse,
    RecallLogResponse,
    RecallPendingItem,
    RecallPendingResponse,
)
from services import photo_meals
from services.recall import (
    log_recall,
    log_recall_image,
    compute_energy_for_quantity,
    compute_gl_for_quantity,
)

logger = logging.getLogger("backend.routers.recall")

router = APIRouter(prefix="/recall", tags=["recall"])

_MEAL_SLOT_ORDER = {"breakfast": 0, "lunch": 1, "dinner": 2, "snacks": 3}

_IST = timezone(timedelta(hours=5, minutes=30))


def _reject_future_date(date_str: Optional[str]) -> None:
    """Diet recall logs what was actually eaten, so a date after IST-today
    isn't a valid log entry yet -- reject it rather than silently accepting
    a meal nobody has eaten."""
    if date_str and date_str > datetime.now(_IST).date().isoformat():
        raise HTTPException(status_code=400, detail="Cannot log a meal for a future date.")


def _sort_recall_rows(rows: list) -> list:
    """Newest Date first; within a date, Breakfast -> Lunch -> Dinner -> Snacks.
    PostgREST's .order() can't express a custom (non-alphabetical) column
    order, so this is applied client-side. Python's sort is stable, so sorting
    by meal_slot first and then by Date (reverse) preserves the meal-slot order
    within each date."""
    rows = sorted(rows, key=lambda r: _MEAL_SLOT_ORDER.get(str(r.get("meal_slot", "")).strip().lower(), 99))
    rows.sort(key=lambda r: r.get("Date") or "", reverse=True)
    return rows


@router.post("/log", response_model=RecallLogResponse)
def recall_log(body: DietRecallLogRequest, user_id: str = Depends(get_current_user)):
    """Log what the user actually ate for a meal slot. Pass recipe_codes (and
    optionally actual_quantities) for whatever was recalled — including the
    planned recipe codes themselves, if that's what they ate; omit
    recipe_codes entirely to log the slot as skipped."""
    _reject_future_date(body.date)
    # recipe_codes (plural) takes priority; fall back to legacy recipe_code
    codes = body.recipe_codes or ([body.recipe_code] if body.recipe_code else None)
    # actual_quantities (plural) takes priority; fall back to legacy actual_quantity
    quantities = body.actual_quantities or ([body.actual_quantity] if body.actual_quantity else None)
    recall_ids = log_recall(
        user_id=user_id,
        plan_id=body.plan_id,
        meal_slot=body.meal_slot,
        date=body.date,
        recipe_codes=codes,
        actual_quantities=quantities,
    )
    return RecallLogResponse(status="ok", recall_ids=recall_ids)


@router.get("", response_model=RecallHistoryResponse)
def get_recall_history(
    date: Optional[str] = Query(None, description="Filter by date YYYY-MM-DD"),
    meal_slot: Optional[MealSlot] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user_id: str = Depends(get_current_user),
):
    """Return the authenticated user's diet recall history: newest date first,
    and within each date, Breakfast -> Lunch -> Dinner -> Snacks."""
    sb = get_supabase()

    def _build_query():
        q = sb.table("DietRecall").select("*").eq("user_id", user_id)
        if date:
            q = q.eq("Date", date)
        if meal_slot:
            q = q.eq("meal_slot", meal_slot.value)
        return q.order("Date", desc=True)

    # Meal-slot ordering isn't expressible via PostgREST's .order(), so fetch
    # every matching row (paginated via fetch_all_rows -- a long-tenured
    # participant's full history can exceed Supabase's 1000-row-per-request
    # cap well before this endpoint's own 2000-row ceiling did anything) and
    # re-sort/paginate client-side.
    resp_data = fetch_all_rows(_build_query)
    sorted_rows = _sort_recall_rows(resp_data)

    # A meal-photo upload (POST /recall/image) writes its DietRecall row with
    # Food_Name="Pending" immediately, so it's already visible here — no
    # filtering needed while it awaits coordinator review.
    page = sorted_rows[offset: offset + limit]
    items = [
        RecallHistoryItem(
            id=r.get("ID"),
            date=r.get("Date"),
            meal_slot=r.get("meal_slot"),
            food_name=r.get("Food_Name"),
            food_qty=r.get("Food_Qty"),
            r_desc=r.get("R_desc"),
            energy_kcal=r.get("Energy_Kcal"),
            gl=r.get("GL"),
            notes=r.get("notes"),
        )
        for r in page
    ]
    return RecallHistoryResponse(items=items, total=len(sorted_rows))


@router.get("/pending", response_model=RecallPendingResponse)
def get_pending_recalls(user_id: str = Depends(get_current_user)):
    sb = get_supabase()
    rows = (
        sb.table("DietRecallBuffer")
        .select("ID, Date, meal_slot, image_url_pre, image_url_post, status")
        .eq("user_id", user_id)
        .order("created_at", desc=True)
        .execute()
        .data
    ) or []
    items = [
        RecallPendingItem(
            id=r.get("ID"),
            date=r.get("Date"),
            meal_slot=r.get("meal_slot"),
            image_url_pre=r.get("image_url_pre"),
            image_url_post=r.get("image_url_post"),
            status=r.get("status") or "pending",
        )
        for r in rows
    ]
    return RecallPendingResponse(items=items, total=len(items))


@router.put("/{recall_id}")
def update_recall(recall_id: str, body: DietRecallUpdateRequest, user_id: str = Depends(get_current_user)):
    """Update a diet recall entry belonging to the authenticated user."""
    updates = {k: v for k, v in {
        "Food_Name": body.food_name,
        "Food_Qty": body.food_qty,
        "meal_slot": body.meal_slot.value if body.meal_slot else None,
        "notes": body.notes,
    }.items() if v is not None}

    if not updates:
        raise HTTPException(status_code=400, detail="No fields provided to update.")

    sb = get_supabase()

    if body.food_qty is not None:
        existing = (
            sb.table("DietRecall")
            .select("Food_Name_desc")
            .eq("ID", recall_id)
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        if existing is None:
            raise HTTPException(status_code=404, detail="Recall entry not found")
        recipe_code = (existing.data or {}).get("Food_Name_desc")
        energy = compute_energy_for_quantity(recipe_code, body.food_qty)
        if energy is not None:
            updates["Energy_Kcal"] = energy
        gl = compute_gl_for_quantity(recipe_code, body.food_qty)
        if gl is not None:
            updates["GL"] = gl

    resp = sb.table("DietRecall").update(updates).eq("ID", recall_id).eq("user_id", user_id).execute()
    if not resp.data:
        raise HTTPException(status_code=404, detail="Recall entry not found")
    return {"status": "updated", "id": recall_id}


@router.delete("/{recall_id}")
def delete_recall(recall_id: str, user_id: str = Depends(get_current_user)):
    """Delete a diet recall entry belonging to the authenticated user. A photo
    meal logged through /api/v2 is deleted with all its dishes."""
    sb = get_supabase()
    meal = photo_meals.find(recall_id, sb)
    if meal and meal.get("user_id") == user_id and meal.get("state") == "active":
        photo_meals.discard(recall_id, "deleted")
        sb.table("MealImageReview").delete().eq("id", meal["review_id"]).execute()
        return {"status": "deleted", "id": recall_id}
    resp = sb.table("DietRecall").delete().eq("ID", recall_id).eq("user_id", user_id).execute()
    if not resp.data:
        raise HTTPException(status_code=404, detail="Recall entry not found")
    return {"status": "deleted", "id": recall_id}


@router.post("/image", response_model=RecallImageResponse)
def recall_image(body: DietRecallImageRequest, user_id: str = Depends(get_current_user)):
    """Upload pre/post meal photo URLs; creates a MealImageReview row (pending)."""
    _reject_future_date(body.date)
    recall_id, review_id = log_recall_image(
        user_id=user_id,
        plan_id=body.plan_id,
        meal_slot=body.meal_slot,
        image_url_pre=body.image_url_pre,
        image_url_post=body.image_url_post,
        note=body.note,
        date=body.date,
    )
    return RecallImageResponse(status="ok", recall_id=recall_id, review_id=review_id)


@router.post("/{recall_id}/identify", response_model=ImageIdentifyResponse)
async def identify_recall_image(recall_id: str, user_id: str = Depends(get_current_user)):
    """Run the food identification pipeline on the pre-meal image for a recall entry.

    Downloads the stored pre-meal image, identifies food items via VLM + ADS recipe
    matching, and returns recipe codes with gram estimates the frontend can use to
    pre-fill the recall form.
    """
    sb = get_supabase()
    row = (
        sb.table("DietRecall")
        .select("ID, user_id, image_url_pre")
        .eq("ID", recall_id)
        .eq("user_id", user_id)
        .maybe_single()
        .execute()
    )
    if row is None or not row.data:
        raise HTTPException(status_code=404, detail="Recall entry not found")

    image_url = row.data.get("image_url_pre")
    if not image_url:
        raise HTTPException(status_code=400, detail="No pre-meal image for this recall entry")

    from services.food_id import identify_image_from_url

    try:
        result = await identify_image_from_url(image_url)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception:
        logger.exception("Food identification failed for recall %s", recall_id)
        raise HTTPException(status_code=500, detail="Food identification failed")

    foods: list[IdentifiedFood] = []
    for fr in result.get("foods", []):
        match = fr.get("match", {})
        qty = fr.get("quantity")
        matched = match.get("matched")
        foods.append(
            IdentifiedFood(
                food_id=fr["food_id"],
                description=matched["recipe_name"] if matched else fr["food_id"],
                recipe_code=matched["recipe_code"] if matched else None,
                recipe_name=matched["recipe_name"] if matched else None,
                quantity_g=qty["quantity_g"] if qty else None,
                quantity_g_min=qty["quantity_g_min"] if qty else None,
                quantity_g_max=qty["quantity_g_max"] if qty else None,
                quantity_confidence=qty["quantity_confidence"] if qty else None,
                match_status=match["status"],
                match_confidence=match["match_confidence"],
            )
        )

    return ImageIdentifyResponse(
        analysis_id=result["analysis_id"],
        foods=foods,
        flags=result.get("flags", []),
    )


@router.get("/coordinator")
def list_coordinator_participants(
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Return all participants with their diet recall compliance summary (coordinator-only)."""
    sb = get_supabase()

    q = sb.table("UserRoles").select("user_id, participant_id, display_name, coordinator_id").eq("role", "participant")
    if role == "coordinator":
        q = q.ilike("participant_id", "A%")
    participants = q.execute().data or []

    if not participants:
        return []

    lookup_ids: list = []
    for p in participants:
        pid = p["user_id"]
        lookup_ids.append(pid)
        lookup_ids.append(f"{pid}@adam.participant")

    since = str(date_type.today() - timedelta(days=90))
    # fetch_all_rows pages past Supabase's 1000-row-per-request cap -- at full
    # study scale (60 subjects x 90 days x 4 meals) this cohort-wide window
    # comfortably exceeds both that cap and the old flat .limit(5000).
    recalls = fetch_all_rows(lambda: (
        sb.table("DietRecall")
        .select("ID, user_id, Date, meal_slot, Food_Name_desc, notes")
        .in_("user_id", lookup_ids)
        .gte("Date", since)
    ))

    planned = fetch_all_rows(lambda: (
        sb.table("Recommendation")
        .select("user_id, Date, Timings, Food_Name_desc")
        .in_("user_id", lookup_ids)
        .gte("Date", since)
    ))

    def _slot_key(uid: str, date_str: str, slot) -> tuple:
        return (uid.split("@")[0], date_str, str(slot or "").strip().lower())
    
    planned_by_key: dict = {}
    for r in planned:
        date_str = (r.get("Date") or "")[:10]
        if r.get("Food_Name_desc"):
            key = _slot_key(r["user_id"], date_str, r.get("Timings"))
            planned_by_key.setdefault(key, set()).add(r["Food_Name_desc"])

    logged_by_key: dict = {}
    for r in recalls:
        date_str = (r.get("Date") or r.get("created_at") or "")[:10]
        key = _slot_key(r["user_id"], date_str, r.get("meal_slot"))
        entry = logged_by_key.setdefault(key, {"codes": set(), "skipped": False, "date": date_str})
        if r.get("notes") == "skipped":
            entry["skipped"] = True
        elif r.get("Food_Name_desc"):
            entry["codes"].add(r["Food_Name_desc"])

    names = staff_names(sb)
    statuses = participant_statuses(sb)
    result = []
    for p in participants:
        pid = p["user_id"]
        combos = {k: v for k, v in logged_by_key.items() if k[0] == pid}
        total = len(combos)
        as_planned = sum(
            1 for key, c in combos.items()
            if not c["skipped"] and c["codes"] and c["codes"] == planned_by_key.get(key, set())
        )
        pct = round(as_planned / total * 100, 1) if total > 0 else None
        dates = sorted({c["date"] for c in combos.values() if c["date"]}, reverse=True)
        result.append({
            "user_id": pid,
            "participant_id": p.get("participant_id"),
            "display_name": p.get("display_name"),
            "recruited_by": recruiter_name(names, p.get("coordinator_id")),
            "status": (statuses.get(pid) or {}).get("status") or "active",
            "can_manage": can_manage(role, user_id, p.get("coordinator_id")),
            "total_logged": total,
            "compliance_pct": pct,
            "last_logged_date": dates[0] if dates else None,
        })

    # A staff member's own participants first: those are the ones they can act on.
    result.sort(key=lambda r: not r["can_manage"])
    return result


@router.get("/coordinator/{participant_id}")
def get_participant_recall_logs(
    participant_id: str,
    days: int = Query(90, ge=7, le=730),
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Return DietRecall and Recommendation data for a specific participant
    (coordinator-only)."""
    sb = get_supabase()

    q = (
        sb.table("UserRoles")
        .select("user_id, participant_id, display_name")
        .eq("user_id", participant_id)
        .eq("role", "participant")
    )
    rows = q.execute().data or []
    if not rows:
        raise HTTPException(status_code=404, detail="Participant not found or no access")
    participant = rows[0]

    email = f"{participant_id}@adam.participant"
    user_filter = [participant_id, email]
    cutoff = str(date_type.today() - timedelta(days=days))

    def fetch_logs():
        rows = (
            sb.table("DietRecall")
            .select("*")
            .in_("user_id", user_filter)
            .gte("Date", cutoff)
            .order("Date", desc=True)
            .limit(500)
            .execute()
            .data
        ) or []
        return _sort_recall_rows(rows)

    def fetch_plan():
        return (
            sb.table("Recommendation")
            .select("Pkey, Date, Timings, Food_Name, Food_Name_desc, Food_Qty, R_desc, Energy_kcal, user_id")
            .in_("user_id", user_filter)
            .gte("Date", cutoff)
            .order("Date", desc=True)
            .limit(500)
            .execute()
            .data
        ) or []

    def fetch_plan_gl():
        # Recommendation itself has no GL column -- GL is only computed and
        # stored on FinalSummary, keyed by (Date, Meal_Time, Recipe_Code).
        # Fetched separately and merged below by that key rather than
        # changing what Recommendation stores.
        return (
            sb.table("FinalSummary")
            .select("Date, Meal_Time, Recipe_Code, GL, Meal_GL")
            .in_("user_id", user_filter)
            .gte("Date", cutoff)
            .limit(500)
            .execute()
            .data
        ) or []

    with ThreadPoolExecutor(max_workers=3) as ex:
        logs_future = ex.submit(fetch_logs)
        plan_future = ex.submit(fetch_plan)
        plan_gl_future = ex.submit(fetch_plan_gl)
        logs = logs_future.result()
        plan_rows = plan_future.result()
        plan_gl_rows = plan_gl_future.result()

    gl_by_key = {
        ((r.get("Date") or "")[:10], str(r.get("Meal_Time") or "").strip().lower(), str(r.get("Recipe_Code") or "").strip().upper()):
        (r.get("GL"), r.get("Meal_GL"))
        for r in plan_gl_rows
    }
    for p in plan_rows:
        key = ((p.get("Date") or "")[:10], str(p.get("Timings") or "").strip().lower(), str(p.get("Food_Name_desc") or "").strip().upper())
        gl, meal_gl = gl_by_key.get(key, (None, None))
        p["GL"] = gl
        p["Meal_GL"] = meal_gl

    dates_set: set = set()
    for r in logs:
        d = (r.get("Date") or "")[:10]
        if d:
            dates_set.add(d)
    for r in plan_rows:
        d = (r.get("Date") or "")[:10]
        if d:
            dates_set.add(d)

    return {
        "participant": {
            "user_id": participant["user_id"],
            "participant_id": participant.get("participant_id"),
            "display_name": participant.get("display_name"),
        },
        "dates": sorted(dates_set, reverse=True),
        "plan": plan_rows,
        "logs": logs,
    }


def _ensure_owns_entry(sb, role: str, staff_id: str, recall_id: str) -> None:
    if role == "admin":
        return
    rows = sb.table("DietRecall").select("user_id").eq("ID", recall_id).limit(1).execute().data
    if not rows:
        raise HTTPException(status_code=404, detail="Recall entry not found")
    ensure_can_manage(sb, role, staff_id, rows[0].get("user_id"))


@router.patch("/coordinator/{recall_id}")
def coordinator_update_recall(
    recall_id: str,
    body: DietRecallUpdateRequest,
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Coordinator edits a diet recall entry."""
    updates = {k: v for k, v in {
        "Food_Name": body.food_name,
        "Food_Qty": body.food_qty,
        "meal_slot": body.meal_slot.value if body.meal_slot else None,
        "notes": body.notes,
    }.items() if v is not None}

    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update.")

    sb = get_supabase()
    _ensure_owns_entry(sb, role, user_id, recall_id)

    if body.food_qty is not None:
        existing = (
            sb.table("DietRecall").select("Food_Name_desc").eq("ID", recall_id).maybe_single().execute()
        )
        if existing is None:
            raise HTTPException(status_code=404, detail="Recall entry not found")
        recipe_code = (existing.data or {}).get("Food_Name_desc")
        energy = compute_energy_for_quantity(recipe_code, body.food_qty)
        if energy is not None:
            updates["Energy_Kcal"] = energy
        gl = compute_gl_for_quantity(recipe_code, body.food_qty)
        if gl is not None:
            updates["GL"] = gl

    resp = sb.table("DietRecall").update(updates).eq("ID", recall_id).execute()
    if not resp.data:
        raise HTTPException(status_code=404, detail="Recall entry not found")
    return resp.data[0]


@router.delete("/coordinator/{recall_id}", status_code=204)
def coordinator_delete_recall(
    recall_id: str,
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Coordinator deletes a diet recall entry."""
    sb = get_supabase()
    _ensure_owns_entry(sb, role, user_id, recall_id)
    resp = sb.table("DietRecall").delete().eq("ID", recall_id).execute()
    if not resp.data:
        raise HTTPException(status_code=404, detail="Recall entry not found")
