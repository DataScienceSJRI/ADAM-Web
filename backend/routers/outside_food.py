import logging
from typing import Optional
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from core.auth import get_current_user
from core.roles import require_coordinator
from models.schemas import OutsideFoodDish, OutsideFoodSwapRequest, OutsideFoodSwapResponse
from services.outside_food import list_cuisine_types, list_eligible_dishes, list_flagged_participants, swap_to_outside_food

logger = logging.getLogger("backend.routers.outside_food")
router = APIRouter(prefix="/outside-foods", tags=["outside-foods"])


@router.get("", response_model=list[OutsideFoodDish])
def get_eligible_dishes(
    cuisine_type: Optional[str] = Query(None, description="Filter to one of GET /outside-foods/cuisine-types, e.g. 'South Indian'"),
    user_id: str = Depends(get_current_user),
):
    """Dishes a participant can pick when swapping a plan slot for an outside
    meal -- cuisine_dishes filtered to their own diet type, and optionally to
    one cuisine_type."""
    return list_eligible_dishes(user_id, cuisine_type=cuisine_type)


@router.get("/cuisine-types", response_model=list[str])
def get_cuisine_types(_user_id: str = Depends(get_current_user)):
    """Distinct cuisine_type values currently in cuisine_dishes, for building
    a filter picker in the app without hardcoding names."""
    return list_cuisine_types()


@router.post("/swap", response_model=OutsideFoodSwapResponse)
def swap(body: OutsideFoodSwapRequest, user_id: str = Depends(get_current_user)):
    """Swap a plan slot to an outside-food meal -- one or more dishes (e.g.
    naan + paneer curry) all count as a SINGLE change against the weekly
    limit, since they're eaten as one meal. Later additions to the same
    date/meal_slot do not consume another allowance, even at the limit.
    When original_recipe_codes is omitted/empty, replaces all planned dishes
    in the slot while retaining outside dishes already added. Explicit codes
    remain supported for clients requesting a partial replacement.
    Pass every dish for the meal via
    recipe_codes/quantities; recipe_code/quantity remain for a single-dish
    swap. Hard-capped at 5 per the participant's own current plan week --
    past that, responds 429 with possible=False and
    reason="weekly_limit_reached" (instead of a 200), so clients that only
    check status code still see it as a hard rejection. reason=
    "not_current_week" if `date` falls outside the participant's current
    plan week (resolved server-side; the client never needs to send which
    week it is), without touching the plan either way -- that case stays a
    200."""
    recipe_codes = body.recipe_codes or ([body.recipe_code] if body.recipe_code else [])
    quantities = body.quantities or ([body.quantity] if body.quantity is not None else [])
    result = swap_to_outside_food(
        user_id=user_id,
        meal_date=body.date,
        meal_slot=body.meal_slot,
        recipe_codes=recipe_codes,
        quantities=quantities,
        original_recipe_codes=body.original_recipe_codes,
    )
    if not result.possible and result.reason == "weekly_limit_reached":
        return JSONResponse(status_code=429, content=result.model_dump())
    return result


@router.get("/flagged")
def get_flagged_participants(
    coordinator_id: str = Depends(get_current_user),
    role: str = Depends(require_coordinator),
):
    return list_flagged_participants(coordinator_id, role)
