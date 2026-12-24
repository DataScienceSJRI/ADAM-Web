"""/api/v2 photo meals. The phone reads the photo itself; the server hands it the
key, keeps what it read and what the participant said, and serves the staff
review. No photo is sent to a model from here."""

import logging
import os
import uuid
from datetime import date as date_type, datetime, time
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator

from core.auth import get_current_user
from core.roles import require_coordinator
from core.supabase import get_supabase
from models.schemas import MealSlot
from routers.recall import _reject_future_date
from services import photo_meals

logger = logging.getLogger("backend.routers.v2_reading")

router = APIRouter()

REASONING_EFFORT = "none"
MAX_COMPLETION_TOKENS = 2000


def reading_model() -> str:
    return os.environ.get("READING_MODEL") or "gpt-6-luna"


# ─── Key for the phone ────────────────────────────────────────────────────────

def _require_member(user_id: str) -> None:
    """A valid sign-in is not enough to be given the key: the account must be one
    the study created."""
    rows = (
        get_supabase().table("UserRoles").select("is_active").eq("user_id", user_id).limit(1).execute().data
    )
    if not rows or rows[0].get("is_active") is False:
        raise HTTPException(status_code=403, detail="Not a study account")


def _remaining_today(user_id: str) -> Optional[int]:
    try:
        cap = int(os.environ.get("READING_DAILY_CAP") or "")
    except ValueError:
        return None
    start = datetime.combine(date_type.today(), time.min).astimezone().isoformat()
    rows = (
        get_supabase().table("MealImageReading").select("model")
        .eq("user_id", user_id).gte("created_at", start).execute().data or []
    )
    # A packaged food's barcode is reported with no model, and costs nothing.
    return max(cap - sum(1 for row in rows if row.get("model")), 0)


@router.get("/reading/config", tags=["reading"])
def reading_config(response: Response, user_id: str = Depends(get_current_user)):
    """What the phone needs to read one photo. READING_OPENAI_API_KEY is a key of
    its own: the server's other OpenAI key is never sent out."""
    _require_member(user_id)
    response.headers["Cache-Control"] = "no-store"
    key = os.environ.get("READING_OPENAI_API_KEY") or None
    enabled = bool(key) and os.environ.get("READING_PAUSED", "").lower() != "true"
    remaining = _remaining_today(user_id)
    return {
        "enabled": enabled,
        "api_key": key if enabled and remaining != 0 else None,
        "model": reading_model(),
        "reasoning_effort": REASONING_EFFORT,
        "max_completion_tokens": MAX_COMPLETION_TOKENS,
        "remaining_today": remaining,
    }


# ─── The meal ─────────────────────────────────────────────────────────────────

class Reading(BaseModel):
    client_reading_id: uuid.UUID
    model: Optional[str] = Field(None, max_length=80)
    prompt_version: Optional[str] = Field(None, max_length=40)
    status: Literal["ok", "no_food", "partial", "failed"]
    error_kind: Optional[str] = Field(None, max_length=80)
    latency_ms: Optional[int] = Field(None, ge=0, le=3_600_000)
    prompt_tokens: Optional[int] = Field(None, ge=0, le=10_000_000)
    cached_tokens: Optional[int] = Field(None, ge=0, le=10_000_000)
    completion_tokens: Optional[int] = Field(None, ge=0, le=10_000_000)
    items: list[dict] = Field(default_factory=list, max_length=32)


class PhotoMealRequest(BaseModel):
    plan_id: str
    meal_slot: MealSlot
    image_url_pre: str = Field(min_length=1, max_length=2000)
    note: Optional[str] = Field(None, max_length=2000)
    date: Optional[str] = None
    reading: Optional[Reading] = None


@router.post("/recall/image", tags=["recall"])
def log_photo_meal(body: PhotoMealRequest, background: BackgroundTasks, user_id: str = Depends(get_current_user)):
    """One photo, taken before eating, with what the phone read from it."""
    _reject_future_date(body.date)
    try:
        recall_id, review_id = photo_meals.create(
            user_id=user_id,
            plan_id=body.plan_id,
            meal_slot=body.meal_slot.value,
            image_url_pre=body.image_url_pre,
            note=body.note,
            day=body.date,
            reading=body.reading.model_dump(mode="json") if body.reading else None,
        )
    except photo_meals.NotYours:
        raise HTTPException(status_code=409, detail="client_reading_id is already in use")
    background.add_task(photo_meals.run_matching, recall_id, 0)
    return {"status": "ok", "recall_id": recall_id, "review_id": review_id}


class Nutrients(BaseModel):
    kcal: Optional[float] = Field(None, ge=0, le=10_000, allow_inf_nan=False)
    protein_g: Optional[float] = Field(None, ge=0, le=100, allow_inf_nan=False)
    carbs_g: Optional[float] = Field(None, ge=0, le=100, allow_inf_nan=False)
    fat_g: Optional[float] = Field(None, ge=0, le=100, allow_inf_nan=False)


class MealItem(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    source: Literal["model", "added", "packaged"]
    model_index: Optional[int] = Field(None, ge=0, le=100)
    barcode: Optional[str] = Field(None, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    unit: Optional[str] = Field(None, max_length=40)
    quantity: Optional[float] = Field(None, ge=0, le=10_000, allow_inf_nan=False)
    grams: Optional[float] = Field(None, ge=0, le=10_000, allow_inf_nan=False)
    nutrients_per_100g: Optional[Nutrients] = None
    gi: Optional[float] = Field(None, ge=0, le=120, allow_inf_nan=False)
    removed: bool = False


class ItemsRequest(BaseModel):
    confirmed: bool = False
    feedback: Optional[str] = Field(None, max_length=200)
    items: list[MealItem] = Field(max_length=30)

    @field_validator("items")
    @classmethod
    def unique_ids(cls, items: list[MealItem]) -> list[MealItem]:
        if len({i.item_id for i in items}) != len(items):
            raise ValueError("item_id must be unique within a meal")
        return items


@router.put("/recall/{recall_id}/items", tags=["recall"])
def set_meal_items(
    recall_id: str,
    body: ItemsRequest,
    background: BackgroundTasks,
    user_id: str = Depends(get_current_user),
):
    """The participant's version of the meal, sent whole each time."""
    meal = photo_meals.find(recall_id)
    if not meal or meal["user_id"] != user_id:
        raise HTTPException(status_code=404, detail="Meal not found")
    try:
        meal = photo_meals.set_items(
            recall_id, [i.model_dump(mode="json") for i in body.items], body.confirmed, body.feedback,
        )
    except photo_meals.MealClosed:
        raise HTTPException(status_code=409, detail="This meal was rejected or deleted")
    if meal["match_status"] == "none":
        background.add_task(photo_meals.run_matching, recall_id, meal["revision"])
    return {"status": "ok", "recall_id": recall_id, "match_status": meal["match_status"]}


@router.get("/feedback/reviews/{review_id}/meal", tags=["feedback"])
def get_review_meal(
    review_id: str,
    _user_id: str = Depends(get_current_user),
    _role: str = Depends(require_coordinator),
):
    """The model's reading, the participant's dishes and the matches."""
    meal = photo_meals.find_by_review(review_id)
    if not meal:
        raise HTTPException(status_code=404, detail="Not a meal read on the phone")
    return photo_meals.detail(meal)
