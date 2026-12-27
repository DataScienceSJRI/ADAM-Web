"""Participants' ratings of the dish and category pictures, and the admin views
used to choose which pictures to redraw."""
import csv
import io
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from postgrest.exceptions import APIError

from core.auth import get_current_user
from core.roles import require_admin
from core.supabase import fetch_all_rows, get_supabase
from models.schemas import ImageFeedbackRequest

router = APIRouter()

logger = logging.getLogger("backend.routers.image_feedback")

_TABLE = "ImageFeedback"
_DUPLICATE = "23505"
_NOT_SAVED = "Could not save the feedback. The database may need the latest update."
_CSV_COLUMNS = [
    "created_at", "user_id", "picture_kind", "code", "name", "variant", "rating", "issues",
    "note", "image_version", "image_sha256", "shown_px", "app_version", "client_feedback_id",
]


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


def _all_answers(sb) -> list[dict]:
    """Every stored answer, oldest first."""
    try:
        return fetch_all_rows(lambda: sb.table(_TABLE).select("*").order("created_at").order("id"))
    except APIError:
        logger.exception("Could not read picture feedback")
        raise HTTPException(status_code=503, detail="Could not read the feedback. The database may need the latest update.")


def _dish_names(sb, rows: list[dict]) -> dict:
    """Recipe_Code -> name for the dishes rated. Only a label, so a failed read
    leaves names out."""
    codes = sorted({r["code"] for r in rows if r["picture_kind"] == "dish"})
    names = {}
    try:
        for start in range(0, len(codes), 200):
            found = (
                sb.table("Recipe").select("Recipe_Code, Recipe_Name")
                .in_("Recipe_Code", codes[start:start + 200]).execute().data or []
            )
            names.update({r["Recipe_Code"]: r.get("Recipe_Name") for r in found})
    except Exception:
        logger.warning("Could not read recipe names for picture feedback", exc_info=True)
    return names


def _file_shown(row: dict) -> tuple:
    """Which picture file an answer is about: its hash, or the app's picture
    version when the phone sent none."""
    return (row["picture_kind"], row["code"], row["variant"], row.get("image_sha256") or row["image_version"])


def summarise(rows: list[dict], names: dict) -> list[dict]:
    """One entry per picture file, worst first. A participant who rated a file
    again counts once, with the newest answer."""
    newest = {}
    for row in sorted(rows, key=lambda r: r.get("created_at") or ""):
        newest[(row["user_id"], *_file_shown(row))] = row

    by_picture = {}
    for row in newest.values():
        by_picture.setdefault(_file_shown(row), []).append(row)

    pictures = []
    for answers in by_picture.values():
        answers.sort(key=lambda r: r.get("created_at") or "")
        issues = {}
        for answer in answers:
            for issue in answer.get("issues") or []:
                issues[issue] = issues.get(issue, 0) + 1
        last = answers[-1]
        pictures.append({
            "picture_kind": last["picture_kind"],
            "code": last["code"],
            "name": names.get(last["code"]) if last["picture_kind"] == "dish" else None,
            "variant": last["variant"],
            "image_sha256": last.get("image_sha256"),
            "image_version": last["image_version"],
            "ratings": len(answers),
            "mean_rating": round(sum(a["rating"] for a in answers) / len(answers), 2),
            "issues": dict(sorted(issues.items(), key=lambda i: (-i[1], i[0]))),
            "notes": [
                {"rating": a["rating"], "note": a["note"], "created_at": a.get("created_at")}
                for a in answers if a.get("note")
            ],
        })
    pictures.sort(key=lambda p: (p["mean_rating"], -p["ratings"], p["picture_kind"], p["code"], p["variant"]))
    return pictures


@router.get("/image-feedback/summary", tags=["image-feedback"])
def get_image_feedback_summary(
    _user_id: str = Depends(get_current_user),
    _role: str = Depends(require_admin),
):
    sb = get_supabase()
    rows = _all_answers(sb)
    return {
        "answers": len(rows),
        "participants": len({r["user_id"] for r in rows}),
        "pictures": summarise(rows, _dish_names(sb, rows)),
    }


def _cell(value):
    """Typed text that a spreadsheet would run as a formula is quoted."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


@router.get("/image-feedback/export.csv", tags=["image-feedback"])
def export_image_feedback(
    _user_id: str = Depends(get_current_user),
    _role: str = Depends(require_admin),
):
    """Every answer, including ones a participant later replaced."""
    sb = get_supabase()
    rows = _all_answers(sb)
    names = _dish_names(sb, rows)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(_CSV_COLUMNS)
    for row in rows:
        values = {
            **row,
            "name": names.get(row["code"]) if row["picture_kind"] == "dish" else None,
            "issues": ";".join(row.get("issues") or []),
            "note": _cell(row.get("note")),
            "app_version": _cell(row.get("app_version")),
        }
        writer.writerow([values.get(column) for column in _CSV_COLUMNS])
    return Response(
        out.getvalue(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="image_feedback.csv"'},
    )
