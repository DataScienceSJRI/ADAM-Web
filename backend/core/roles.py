import logging

from fastapi import Depends, HTTPException
from core.auth import get_current_user
from core.supabase import get_supabase

logger = logging.getLogger("backend.roles")


def get_current_role(user_id: str = Depends(get_current_user)) -> str:
    resp = get_supabase().table("UserRoles").select("role").eq("user_id", user_id).limit(1).execute()
    if not resp.data:
        return "participant"
    return resp.data[0]["role"]


def require_coordinator(role: str = Depends(get_current_role)) -> str:
    if role not in ("coordinator", "admin"):
        raise HTTPException(status_code=403, detail="Coordinator or admin access required")
    return role


def require_admin(role: str = Depends(get_current_role)) -> str:
    if role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return role


def staff_names(sb) -> dict[str, str]:
    """Staff user_id -> the name shown in "Recruited by": their display name,
    or the part of their address before the @."""
    rows = (
        sb.table("UserRoles").select("user_id, display_name")
        .in_("role", ["coordinator", "admin"]).execute().data or []
    )
    return {r["user_id"]: r.get("display_name") or r["user_id"].split("@")[0] for r in rows}


def recruiter_name(names: dict[str, str], coordinator_id: str | None) -> str | None:
    if not coordinator_id:
        return None
    return names.get(coordinator_id) or coordinator_id.split("@")[0]


PARTICIPANT_STATUSES = ("active", "completed", "lost_to_follow_up", "discontinued")


def participant_statuses(sb, user_ids: list[str] | None = None) -> dict[str, dict]:
    """user_id -> its ParticipantStatus row. A participant with no row is active.
    A database without the table yet (migration not run) counts everyone active."""
    try:
        query = sb.table("ParticipantStatus").select("user_id, status, note, changed_by, changed_at")
        if user_ids is not None:
            query = query.in_("user_id", user_ids)
        return {r["user_id"]: r for r in (query.execute().data or [])}
    except Exception:
        logger.warning("Could not read ParticipantStatus; treating participants as active", exc_info=True)
        return {}


def participant_status(sb, user_id: str) -> str:
    return (participant_statuses(sb, [user_id]).get(user_id) or {}).get("status") or "active"


def can_manage(role: str, staff_id: str, coordinator_id: str | None) -> bool:
    """Every staff member sees every participant; only the one who recruited a
    participant, or an admin, changes anything about them."""
    return role == "admin" or coordinator_id == staff_id


def ensure_can_manage(sb, role: str, staff_id: str, participant_id: str | None) -> None:
    if role == "admin":
        return
    rows = (
        sb.table("UserRoles").select("coordinator_id")
        .eq("user_id", participant_id).eq("role", "participant").limit(1).execute().data
    )
    if not rows or not can_manage(role, staff_id, rows[0].get("coordinator_id")):
        raise HTTPException(
            status_code=403,
            detail="Only the person who recruited this participant, or an admin, can change this.",
        )


def gets_plans(user_id: str) -> bool:
    """New meal plans are made only for enabled participants who are still active in the study."""
    return is_user_active(user_id) and participant_status(get_supabase(), user_id) == "active"


def is_user_active(user_id: str) -> bool:
    resp = get_supabase().table("UserRoles").select("is_active").eq("user_id", user_id).limit(1).execute()
    if not resp.data:
        return True
    return resp.data[0].get("is_active") is not False
