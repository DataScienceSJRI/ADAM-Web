import logging
import os
import re
from datetime import datetime, timezone
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from core.auth import get_current_user
from core.roles import (
    PARTICIPANT_STATUSES, can_manage, ensure_can_manage, get_current_role, participant_statuses,
    recruiter_name, require_coordinator, staff_names,
)
from core.supabase import get_supabase, fetch_all_rows
from services.user_admin import delete_participant_data

logger = logging.getLogger("backend.routers.users")
router = APIRouter(prefix="/users", tags=["users"])

_PARTICIPANT_PASSWORD = os.getenv("PARTICIPANT_DEFAULT_PASSWORD", "")

# "test" -> P001, P002... (dummy/QA accounts). "participant" -> A001, A002... (real study participants).
_GROUP_PREFIXES = {"test": "P", "participant": "A"}


class CreateParticipantRequest(BaseModel):
    display_name: str
    group: Literal["test", "participant"] = "test"


class SetActiveRequest(BaseModel):
    is_active: bool


class ParticipantResponse(BaseModel):
    user_id: str
    participant_id: str
    display_name: str | None
    coordinator_id: str | None
    recruited_by: str | None = None
    status: str = "active"
    status_note: str | None = None
    status_changed_at: str | None = None
    can_manage: bool = True
    onboarding_id: str | None = None
    plan_status: str | None = None
    plan_id: str | None = None
    has_plan_rows: bool = False
    plan_status_stale: bool = False
    last_plan_at: str | None = None
    created_at: str | None = None
    password: str | None = None
    whatsapp_phone: str | None = None
    whatsapp_activated: bool = False
    is_active: bool = True


@router.post("", response_model=ParticipantResponse)
def create_participant(
    body: CreateParticipantRequest,
    coordinator_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Create a new participant account. Only coordinators and admins can do this."""
    if body.group == "test" and role != "admin":
        raise HTTPException(status_code=403, detail="Only admins can create test accounts")

    sb = get_supabase()

    # Auto-generate next ID for this group: P001_JOHN, P002_PRIYA... (test) or A001_JOHN... (participant)
    prefix = _GROUP_PREFIXES[body.group]
    existing = sb.table("UserRoles").select("participant_id").eq("role", "participant").execute()
    max_num = 0
    for row in (existing.data or []):
        pid = row.get("participant_id") or ""
        m = re.match(rf"^{prefix}(\d+)", pid.upper())
        if m:
            max_num = max(max_num, int(m.group(1)))

    # Build name slug: first word of display_name, uppercase letters/digits only, max 10 chars
    first_word = (body.display_name.strip().split()[0] if body.display_name.strip() else "")
    name_slug = re.sub(r"[^A-Z0-9]", "", first_word.upper())[:10]
    participant_id = f"{prefix}{max_num + 1:03d}_{name_slug}" if name_slug else f"{prefix}{max_num + 1:03d}"

    email = f"{participant_id}@adam.participant"

    # Create Supabase auth account — non-fatal so the UserRoles entry is always created
    # even if auth account creation fails (coordinator can create it manually later).
    auth_ok = False
    if _PARTICIPANT_PASSWORD:
        try:
            sb.auth.admin.create_user({
                "email": email,
                "password": _PARTICIPANT_PASSWORD,
                "email_confirm": True,
            })
            auth_ok = True
        except Exception as exc:
            logger.warning("Could not create auth account for %s: %s", participant_id, exc)
    else:
        logger.warning("PARTICIPANT_DEFAULT_PASSWORD not set — skipping auth account creation for %s", participant_id)

    sb.table("UserRoles").insert({
        "user_id": participant_id,
        "role": "participant",
        "coordinator_id": coordinator_id,
        "display_name": body.display_name.strip(),
        "participant_id": participant_id,
    }).execute()

    logger.info("Created participant %s by coordinator %s (auth_account=%s)", participant_id, coordinator_id, auth_ok)
    return ParticipantResponse(
        user_id=participant_id,
        participant_id=participant_id,
        display_name=body.display_name.strip(),
        coordinator_id=coordinator_id,
        password=_PARTICIPANT_PASSWORD if auth_ok else None,
    )


@router.get("", response_model=list[ParticipantResponse])
def list_participants(
    user_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """List participants. Admin sees all whereas the coordinators will only see thei own participants without the prefix P"""
    sb = get_supabase()
    query = sb.table("UserRoles").select(
        "user_id, participant_id, display_name, coordinator_id, created_at, is_active"
    ).eq("role", "participant")
    if role == "coordinator":
        query = query.ilike("participant_id", "A%")
    participants = query.order("participant_id").execute().data or []

    if not participants:
        return []

    # Enrich with latest plan status

    p_ids = [p["user_id"] for p in participants]
    sessions = fetch_all_rows(lambda: (
        sb.table("BE_Onboarding_Sessions")
        .select("onboarding_id, user_id, plan_status, created_at, updated_at, plan_id, next_plan_at")
        .in_("user_id", p_ids)
        .order("created_at", desc=True)
    ))
    session_map: dict = {}
    for s in sessions:
        uid = s.get("user_id")
        if uid and uid not in session_map:
            session_map[uid] = s

    plan_ids = [s["plan_id"] for s in session_map.values() if s.get("plan_id")]
    plan_row_counts: dict[str, int] = {}
    if plan_ids:
        # Supabase caps a single response at 1000 rows regardless of .limit() --
        # fetch_all_rows pages through so this doesn't silently under-count
        # plan_row_counts once total rows across all plans crosses 1000.
        plan_rows = fetch_all_rows(lambda: (
            sb.table("Recommendation")
            .select("plan_id")
            .in_("plan_id", plan_ids)
        ))
        for row in plan_rows:
            plan_id = row.get("plan_id")
            if plan_id:
                plan_row_counts[plan_id] = plan_row_counts.get(plan_id, 0) + 1

    whatsapp_rows = (
        sb.table("WH_Users")
        .select("user_id, phone, activated_at")
        .in_("user_id", p_ids)
        .execute()
        .data or []
    )
    whatsapp_map = {w["user_id"]: w for w in whatsapp_rows if w.get("user_id")}

    # plan_status alone is unreliable: _write_plan_status only ever overwrites
    # plan_status on an error, never next_plan_at -- so a stray/duplicate
    # retry that ran (and failed) AFTER a real successful completion leaves
    # plan_status looking like "still failing" even though the participant's
    # latest week genuinely completed (next_plan_at only gets set by
    # _schedule_next_week_job, called only from the success path). next_plan_at
    # sitting in the future means a real success happened more recently than
    # whatever set this error -- same signal used by /status/infeasible.
    now_iso = datetime.now(timezone.utc).isoformat()

    names = staff_names(sb)
    statuses = participant_statuses(sb)
    result = []
    for p in participants:
        s = session_map.get(p["user_id"], {})
        w = whatsapp_map.get(p["user_id"], {})
        plan_id = s.get("plan_id")
        next_plan_at = s.get("next_plan_at")
        result.append(ParticipantResponse(
            user_id=p["user_id"],
            participant_id=p.get("participant_id") or "",
            display_name=p.get("display_name"),
            coordinator_id=p.get("coordinator_id"),
            recruited_by=recruiter_name(names, p.get("coordinator_id")),
            onboarding_id=s.get("onboarding_id"),
            plan_status=s.get("plan_status"),
            plan_id=plan_id,
            has_plan_rows=bool(plan_id and plan_row_counts.get(plan_id, 0) > 0),
            plan_status_stale=bool(next_plan_at and str(next_plan_at) > now_iso),
            last_plan_at=s.get("updated_at") or s.get("created_at"),
            created_at=p.get("created_at"),
            whatsapp_phone=w.get("phone"),
            whatsapp_activated=bool(w.get("activated_at")),
            is_active=p.get("is_active") is not False,
            status=(statuses.get(p["user_id"]) or {}).get("status") or "active",
            status_note=(statuses.get(p["user_id"]) or {}).get("note"),
            status_changed_at=(statuses.get(p["user_id"]) or {}).get("changed_at"),
            can_manage=can_manage(role, user_id, p.get("coordinator_id")),
        ))
    return result


@router.patch("/{user_id}/active")
def set_participant_active(
    user_id: str,
    body: SetActiveRequest,
    coordinator_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Enable/disable a participant. A disabled participant gets no plan
    generation (new requests and the next auto-scheduled week are blocked;
    an already-running generation is left to finish) and no notifications
    of any kind, proactive or reply -- see core.roles.is_user_active's
    call sites. Admins can toggle any participant; coordinators only their
    own."""
    sb = get_supabase()
    query = sb.table("UserRoles").select("user_id, coordinator_id").eq("user_id", user_id).eq("role", "participant")
    existing = query.limit(1).execute().data
    if not existing:
        raise HTTPException(status_code=404, detail=f"Participant {user_id} not found")
    if role == "coordinator" and existing[0].get("coordinator_id") != coordinator_id:
        raise HTTPException(status_code=403, detail="Not your participant")

    sb.table("UserRoles").update({"is_active": body.is_active}).eq("user_id", user_id).execute()
    logger.info(
        "Participant %s set to is_active=%s by %s", user_id, body.is_active, coordinator_id,
    )
    return {"status": "ok", "user_id": user_id, "is_active": body.is_active}


class SetStatusRequest(BaseModel):
    status: str
    note: str | None = None


@router.patch("/{user_id}/status")
def set_participant_status(
    user_id: str,
    body: SetStatusRequest,
    staff_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Record where a participant stands in the study. Anyone not "active" gets
    no new meal plans and is left out of the missing-menu warnings."""
    if body.status not in PARTICIPANT_STATUSES:
        raise HTTPException(status_code=422, detail=f"Status must be one of {', '.join(PARTICIPANT_STATUSES)}")
    sb = get_supabase()
    found = sb.table("UserRoles").select("user_id").eq("user_id", user_id).eq("role", "participant").limit(1).execute().data
    if not found:
        raise HTTPException(status_code=404, detail=f"Participant {user_id} not found")
    ensure_can_manage(sb, role, staff_id, user_id)
    row = {
        "user_id": user_id,
        "status": body.status,
        "note": (body.note or "").strip() or None,
        "changed_by": staff_id,
        "changed_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        sb.table("ParticipantStatus").upsert(row, on_conflict="user_id").execute()
    except Exception:
        logger.exception("Could not save the status of %s", user_id)
        raise HTTPException(status_code=503, detail="Could not save the status. The database may need the latest update.")
    logger.info("Participant %s status set to %s by %s", user_id, body.status, staff_id)
    return {"status": "ok", "user_id": user_id, "participant_status": body.status}


@router.delete("/{user_id}")
def delete_participant(
    user_id: str,
    coordinator_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    """Permanently delete a participant and every row of their data
    (Recommendation, FinalSummary, DietRecall, etc.) plus their Supabase
    Auth account. Irreversible -- the participant must already be disabled
    (PATCH .../active with is_active=false) before this is allowed, as a
    safety rail against deleting someone still in active use. Admins can
    delete any participant; coordinators only their own."""
    sb = get_supabase()
    query = sb.table("UserRoles").select("user_id, coordinator_id, is_active, participant_id, display_name").eq("user_id", user_id).eq("role", "participant")
    existing = query.limit(1).execute().data
    if not existing:
        raise HTTPException(status_code=404, detail=f"Participant {user_id} not found")
    row = existing[0]
    if role == "coordinator" and row.get("coordinator_id") != coordinator_id:
        raise HTTPException(status_code=403, detail="Not your participant")
    if row.get("is_active") is not False:
        raise HTTPException(status_code=400, detail="Disable the participant before deleting")

    # Real participants (participant_id starting "A", same convention as
    # services/plan_retry_sweep.py etc.) get backed up before deletion;
    # test/P-accounts don't -- their data has no retention value, so skip
    # the Storage upload and metadata row entirely.
    participant_id = row.get("participant_id") or ""
    is_real_participant = participant_id.strip().upper().startswith("A")

    deleted, backup_url = delete_participant_data(
        sb, user_id,
        participant_id=participant_id,
        display_name=row.get("display_name"),
        deleted_by=coordinator_id,
        backup=is_real_participant,
    )
    if is_real_participant and not deleted:
        # The pre-delete snapshot didn't save -- abort before touching any
        # real data rather than delete something with no backup on file.
        raise HTTPException(status_code=500, detail="Could not save a backup before deleting -- nothing was deleted. Try again or check Storage/DeletedParticipantsBackup access.")

    logger.warning("Participant %s permanently deleted by %s (backed up=%s) -- rows removed: %s", user_id, coordinator_id, is_real_participant, deleted)
    return {"status": "ok", "user_id": user_id, "deleted": deleted, "backup_url": backup_url}


@router.get("/me/role")
def get_my_role(
    user_id: str = Depends(get_current_user),
    role: str = Depends(get_current_role),
):
    sb = get_supabase()
    row = sb.table("UserRoles").select("display_name, participant_id").eq("user_id", user_id).limit(1).execute()
    info = row.data[0] if row.data else {}
    return {
        "user_id": user_id,
        "role": role,
        "display_name": info.get("display_name"),
        "participant_id": info.get("participant_id"),
    }
