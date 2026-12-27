from enum import Enum
from pydantic import BaseModel, Field, field_validator
from typing import Annotated, Literal, Optional, List
from uuid import UUID


class GeneratePlanRequest(BaseModel):
    week_no: int = 1
    onboarding_id: Optional[str] = None
    target_user_id: Optional[str] = None
    start_date: Optional[str] = None

    model_config = {"json_schema_extra": {"example": {"week_no": 1, "onboarding_id": "a1b2c3d4-0000-0000-0000-000000000000"}}}


class GeneratePlanResponse(BaseModel):
    status: str
    rows_written: int
    plan_id: Optional[str] = None
    onboarding_id: Optional[str] = None
    optimization_status: Optional[str] = None
    message: Optional[str] = None


class PlanSummary(BaseModel):
    plan_id: str
    onboarding_id: Optional[str] = None
    week_no: Optional[int] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    row_count: int


class PlanStatusResponse(BaseModel):
    has_plan: bool
    row_count: int
    plans: list[PlanSummary]


class MealSlot(str, Enum):
    BREAKFAST = "breakfast"
    LUNCH = "lunch"
    DINNER = "dinner"
    SNACK = "snacks"


# DB Recommendation.Timings stores "Snacks" (plural) for snack slot
SLOT_TO_TIMINGS: dict = {
    MealSlot.BREAKFAST: "Breakfast",
    MealSlot.LUNCH: "Lunch",
    MealSlot.DINNER: "Dinner",
    MealSlot.SNACK: "Snacks",
}


class IntensityLevel(str, Enum):
    LIGHT = "Light"
    MODERATE = "Moderate"
    VIGOROUS = "Vigorous"


class TimeOfDay(str, Enum):
    MORNING = "Morning"
    AFTERNOON = "Afternoon"
    EVENING = "Evening"
    NIGHT = "Night"


class ReactionType(str, Enum):
    LIKE = "like"
    DISLIKE = "dislike"


class LoginRequest(BaseModel):
    email: str
    password: str

    model_config = {"json_schema_extra": {"example": {"email": "user@example.com", "password": "yourpassword"}}}


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user_id: str


class RefreshRequest(BaseModel):
    refresh_token: str

    model_config = {"json_schema_extra": {"example": {"refresh_token": "your-refresh-token-here"}}}


class ActivityLogRequest(BaseModel):
    pa_name: str
    duration_min: int
    intensity: IntensityLevel
    date: Optional[str] = None

    model_config = {"json_schema_extra": {"example": {"pa_name": "Walking", "duration_min": 30, "intensity": "Light", "date": "2026-06-12"}}}


class MealReactionRequest(BaseModel):
    plan_id: str
    date: str
    meal_slot: MealSlot
    recipe_codes: List[str]
    reaction: ReactionType

    model_config = {"json_schema_extra": {"example": {"plan_id": "abc-123", "date": "2026-05-22", "meal_slot": "breakfast", "recipe_codes": ["A001745", "A004981"], "reaction": "like"}}}


class DietRecallLogRequest(BaseModel):
    plan_id: str
    date: Optional[str] = None
    meal_slot: MealSlot
    recipe_code: Optional[str] = None              # single recipe (legacy)
    recipe_codes: Optional[List[str]] = None       # multiple recipes (preferred)
    actual_quantity: Optional[str] = None          # single quantity (legacy)
    actual_quantities: Optional[List[str]] = None  # one per recipe_codes entry (preferred)

    model_config = {"json_schema_extra": {"example": {"plan_id": "abc-123", "date": "2026-05-22", "meal_slot": "breakfast", "recipe_codes": ["B000029", "A001234"], "actual_quantities": ["0.8", "1.0"]}}}


class DietRecallUpdateRequest(BaseModel):
    food_name: Optional[str] = None
    food_qty: Optional[str] = None
    meal_slot: Optional[MealSlot] = None
    notes: Optional[str] = None

    model_config = {"json_schema_extra": {"example": {"food_name": "Idli", "food_qty": "0.75", "meal_slot": "breakfast", "notes": "ate less"}}}


class DietRecallImageRequest(BaseModel):
    plan_id: str
    meal_slot: MealSlot
    image_url_pre: Optional[str] = None
    image_url_post: Optional[str] = None
    note: Optional[str] = None
    date: Optional[str] = None  # YYYY-MM-DD; defaults to today server-side if omitted

    model_config = {"json_schema_extra": {"example": {"plan_id": "abc-123", "meal_slot": "breakfast", "image_url_pre": "https://<project>.supabase.co/storage/v1/object/public/meal-images/user/breakfast/pre_123.jpg", "image_url_post": None, "note": "Had less rice than usual", "date": "2026-05-22"}}}


class RecipeWithQty(BaseModel):
    recipe_code: str
    recipe_name: Optional[str] = None
    quantity: float
    unit: str = "serving"
    gl: Optional[float] = None


class OnDemandReplacementRequest(BaseModel):
    date: str
    meal_slot: MealSlot
    recipe_codes: List[str]
    original_recipe_codes: Optional[List[str]] = None  # only these are replaced; omitted/empty replaces the whole slot

    model_config = {"json_schema_extra": {"example": {"date": "2026-05-22", "meal_slot": "breakfast", "recipe_codes": ["A001745"], "original_recipe_codes": ["A002798"]}}}


class OnDemandReplacementResponse(BaseModel):
    possible: bool
    combination: Optional[List[RecipeWithQty]] = None


class SwapItem(RecipeWithQty):
    energy_kcal: Optional[float] = None


class SwapAlternative(BaseModel):
    text: str                     # "0.5 cup of Rice and 1 cup of Dal"
    items: List[SwapItem]
    gl: float
    energy_kcal: float


class SwapResponse(BaseModel):
    """/api/v2. Quantities are absolute amounts in `unit` (v1 answers with
    proportions of a portion)."""
    possible: bool
    reason: Optional[str] = None      # short code; `message` is what to show
    message: Optional[str] = None
    combination: Optional[List[SwapItem]] = None
    alternatives: List[SwapAlternative] = []


class OutsideFoodDish(BaseModel):
    recipe_code: str
    recipe_name: str
    cuisine_type: Optional[str] = None
    unit: str = "serving"


# Counted in the dish's own pieces or servings. Some normal portions are already
# 25 pieces, so the ceiling only stops nonsense.
EatenQuantity = Annotated[float, Field(gt=0, le=100)]


class OutsideFoodSwapRequest(BaseModel):
    date: str
    meal_slot: MealSlot
    recipe_code: Optional[str] = None  # back-compat: single-dish swap
    quantity: Optional[EatenQuantity] = None  # back-compat: single-dish swap
    # Whole-meal swap: every dish eaten as part of this one outside-food meal (e.g.
    # naan + paneer curry). All of them together count as ONE change against the
    # weekly limit -- use this instead of recipe_code/quantity for multi-dish meals.
    recipe_codes: Optional[List[str]] = None
    quantities: Optional[List[EatenQuantity]] = None
    original_recipe_codes: Optional[List[str]] = None  # optional partial replacement; otherwise replace planned dishes, retaining outside dishes

    model_config = {"json_schema_extra": {"example": {"date": "2026-05-22", "meal_slot": "lunch", "recipe_codes": ["A001745", "A001746"], "quantities": [1.0, 1.0]}}}


class OutsideFoodSwapResponse(BaseModel):
    possible: bool
    reason: Optional[str] = None  # stable code, e.g. "weekly_limit_reached" -- for client logic, not display
    message: Optional[str] = None  # human-readable text for the same case, safe to show to the user
    week_count: int
    week_limit: int = 5
    gl: Optional[float] = None  # total GL across every dish in this meal
    energy_kcal: Optional[float] = None  # total energy across every dish in this meal
    combination: Optional[List[RecipeWithQty]] = None  # per-dish breakdown


class RegisterTokenRequest(BaseModel):
    device_token: str
    platform: str

    model_config = {"json_schema_extra": {"example": {"device_token": "onesignal-player-id-here", "platform": "android"}}}


class LinkPhoneRequest(BaseModel):
    user_id: str
    phone: str
class ContactParticipantRequest(BaseModel):
    user_id: str
    missing_slots: List[str] = []


class RecipeIssueStatusRequest(BaseModel):
    status: Literal["open", "fixed"]


class UserProfileResponse(BaseModel):
    user_id: str
    age: Optional[int] = None
    gender: Optional[str] = None
    weight: Optional[float] = None
    height: Optional[float] = None
    hba1c: Optional[float] = None
    activity_level: Optional[str] = None
    diet_restrictions: Optional[str] = None
    dietary_type: Optional[str] = None
    non_veg_days: Optional[List[str]] = None
    non_veg_types: Optional[List[str]] = None
    millets_preferred: Optional[bool] = None
    breakfast_time: Optional[str] = None
    lunch_time: Optional[str] = None
    dinner_time: Optional[str] = None
    step_count: Optional[int] = None
    profile_url: Optional[str] = None


class UserProfileUpdateRequest(BaseModel):
    age: Optional[int] = None
    gender: Optional[str] = None
    weight: Optional[float] = None
    height: Optional[float] = None
    hba1c: Optional[float] = None
    activity_level: Optional[str] = None
    diet_restrictions: Optional[str] = None
    dietary_type: Optional[str] = None
    non_veg_days: Optional[List[str]] = None
    non_veg_types: Optional[List[str]] = None
    millets_preferred: Optional[bool] = None
    breakfast_time: Optional[str] = None
    lunch_time: Optional[str] = None
    dinner_time: Optional[str] = None
    step_count: Optional[int] = None
    profile_url: Optional[str] = None

    model_config = {"json_schema_extra": {"example": {
        "age": 35,
        "gender": "Female",
        "weight": 65,
        "height": 160,
        "hba1c": 6.5,
        "activity_level": "Sedentary",
        "diet_restrictions": "Gluten Free",
        "dietary_type": "Non Veg",
        "non_veg_days": ["Sat", "Sun"],
        "non_veg_types": ["Chicken", "Fish"],
        "millets_preferred": True,
        "breakfast_time": "08:30:00",
        "lunch_time": "13:00:00",
        "dinner_time": "19:30:00",
        "step_count": 6000,
    }}}


class DailyMealItem(BaseModel):
    Pkey: Optional[int] = None
    user_id: Optional[str] = None
    WeekNo: Optional[int] = None
    Date: Optional[str] = None
    Timings: Optional[str] = None
    Food_Name: Optional[str] = None
    Food_Name_desc: Optional[str] = None
    Food_Qty: Optional[float] = None
    R_desc: Optional[str] = None
    Energy_kcal: Optional[float] = None
    GL: Optional[float] = None
    Recipe_weight_optimal_g: Optional[float] = None
    is_outside_food: bool = False

    model_config = {"extra": "allow"}


class TimingSummary(BaseModel):
    timing: str
    total_kcal: Optional[float] = None
    total_gl: Optional[float] = None


class DailyPlanResponse(BaseModel):
    date: str
    meals: List[DailyMealItem]
    total_kcal: Optional[float] = None
    total_gl: Optional[float] = None
    by_timing: List[TimingSummary] = []


class ReplacementsResponse(BaseModel):
    date: str
    day: int
    meal_slot: MealSlot
    original_gl: Optional[float] = None
    same_category: List[List[RecipeWithQty]]
    new_mapping: List[List[RecipeWithQty]] = []


class ActivityLogResponse(BaseModel):
    status: str
    activity_id: str


class RecallLogResponse(BaseModel):
    status: str
    recall_ids: List[str]


class RecallImageResponse(BaseModel):
    status: str
    recall_id: str
    review_id: str


class RecallPendingItem(BaseModel):
    id: Optional[str] = None
    date: Optional[str] = None
    meal_slot: Optional[str] = None
    image_url_pre: Optional[str] = None
    image_url_post: Optional[str] = None
    status: str = "pending"


class RecallPendingResponse(BaseModel):
    items: List[RecallPendingItem]
    total: int


class ReactionResponse(BaseModel):
    status: str


class ActivityHistoryItem(BaseModel):
    id: Optional[str] = None
    pa_name: Optional[str] = None
    duration_min: Optional[int] = None
    intensity: Optional[str] = None
    time_of_day: Optional[str] = None
    date: Optional[str] = None

    model_config = {"extra": "allow"}


class ActivityHistoryResponse(BaseModel):
    items: List[ActivityHistoryItem]
    total: int


class RecallHistoryItem(BaseModel):
    id: Optional[str] = None
    date: Optional[str] = None
    meal_slot: Optional[str] = None
    food_name: Optional[str] = None
    food_qty: Optional[float] = None
    r_desc: Optional[str] = None
    energy_kcal: Optional[float] = None
    gl: Optional[float] = None
    notes: Optional[str] = None

    model_config = {"extra": "allow"}


class RecallHistoryResponse(BaseModel):
    items: List[RecallHistoryItem]
    total: int


class ReactionItem(BaseModel):
    id: Optional[str] = None
    date: Optional[str] = None
    meal_slot: Optional[str] = None
    recipe_codes: Optional[list] = None
    reaction: Optional[str] = None

    model_config = {"extra": "allow"}


class ReactionsListResponse(BaseModel):
    items: List[ReactionItem]
    total: int


class WebReactionType(str, Enum):
    LIKED = "liked"
    DISLIKED = "disliked"


class LikedRecipeItem(BaseModel):
    Recipe_Code: str
    Recipe_Name: Optional[str] = None
    Recipe_Category: Optional[str] = None

    model_config = {"extra": "allow"}


class LikedRecipesResponse(BaseModel):
    items: List[LikedRecipeItem]
    total: int


class RecipeReactionRequest(BaseModel):
    plan_id: str
    recipe_code: str
    reaction: ReactionType
    date: Optional[str] = None

    model_config = {"json_schema_extra": {"example": {"plan_id": "abc-123", "recipe_code": "A001745", "reaction": "like", "date": "2026-05-29"}}}


class WebMealReactionRequest(BaseModel):
    plan_id: str
    recommendation_pkey: Optional[int] = None
    date: Optional[str] = None
    timings: Optional[str] = None
    reaction: WebReactionType

    model_config = {"json_schema_extra": {"example": {
        "plan_id": "abc-123",
        "recommendation_pkey": None,
        "date": "2026-05-22",
        "timings": "Breakfast",
        "reaction": "liked",
    }}}


class MealCardReactionRequest(BaseModel):
    recommendation_pkey: int
    recipe_code: str
    meal_time: str
    reaction: Optional[WebReactionType] = None

    model_config = {"json_schema_extra": {"example": {
        "recommendation_pkey": 4821,
        "recipe_code": "A001745",
        "meal_time": "Breakfast",
        "reaction": "disliked",
    }}}


class IdentifiedFood(BaseModel):
    food_id: str
    description: str
    recipe_code: Optional[str] = None
    recipe_name: Optional[str] = None
    quantity_g: Optional[float] = None
    quantity_g_min: Optional[float] = None
    quantity_g_max: Optional[float] = None
    quantity_confidence: Optional[str] = None
    match_status: str
    match_confidence: float


class ImageIdentifyResponse(BaseModel):
    analysis_id: str
    foods: List[IdentifiedFood]
    flags: List[str]


class WebReactionItem(BaseModel):
    id: Optional[int] = None
    plan_id: Optional[str] = None
    recommendation_pkey: Optional[int] = None
    date: Optional[str] = None
    timings: Optional[str] = None
    user_id: Optional[str] = None
    reaction: Optional[str] = None
    created_at: Optional[str] = None

    model_config = {"extra": "allow"}


class WebReactionsListResponse(BaseModel):
    items: List[WebReactionItem]
    total: int


class PreferenceItem(BaseModel):
    id: Optional[str] = None
    meal_time: Optional[str] = None
    dish_type: Optional[str] = None
    sub_category: Optional[str] = None
    reaction: Optional[str] = None
    onboarding_id: Optional[str] = None

    model_config = {"extra": "allow"}


class PreferenceCreateRequest(BaseModel):
    meal_time: str
    sub_category: str
    dish_type: Optional[str] = None
    reaction: Literal["liked", "disliked"] = "liked"

    model_config = {"json_schema_extra": {"example": {
        "meal_time": "Breakfast", "sub_category": "A1A", "dish_type": None, "reaction": "liked",
    }}}


class PreferenceBulkCreateRequest(BaseModel):
    meal_time: str
    sub_categories: List[str]
    dish_type: Optional[str] = None
    reaction: Literal["liked", "disliked"] = "liked"

    model_config = {"json_schema_extra": {"example": {
        "meal_time": "Breakfast", "sub_categories": ["A1A", "A1B", "A1C"], "dish_type": None, "reaction": "liked",
    }}}


class PreferenceUpdateRequest(BaseModel):
    meal_time: Optional[str] = None
    dish_type: Optional[str] = None
    sub_category: Optional[str] = None
    reaction: Optional[Literal["liked", "disliked"]] = None

    model_config = {"json_schema_extra": {"example": {"meal_time": "Breakfast", "dish_type": "Main", "sub_category": "A1A", "reaction": "disliked"}}}


class WeightLogRequest(BaseModel):
    weight_kg: float
    date: Optional[str] = None

    model_config = {"json_schema_extra": {"example": {"weight_kg": 72.5, "date": "2026-06-22"}}}


class WeightLogUpdateRequest(BaseModel):
    weight_kg: Optional[float] = None
    date: Optional[str] = None

    model_config = {"json_schema_extra": {"example": {"weight_kg": 73.0, "date": "2026-06-22"}}}


class WeightLogResponse(BaseModel):
    status: str
    id: str


class WeightLogItem(BaseModel):
    id: Optional[str] = None
    weight_kg: Optional[float] = None
    date: Optional[str] = None

    model_config = {"extra": "allow"}


ImageIssue = Literal[
    "wrong_dish", "wrong_items", "wrong_serving", "wrong_amount", "colour_texture",
    "looks_artificial", "unclear", "unappetising", "other",
]


def _storable(value: Optional[str]) -> Optional[str]:
    """Without the characters the database cannot hold; blank is null."""
    if value is None:
        return None
    return value.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8").strip() or None


class ImageFeedbackRequest(BaseModel):
    client_feedback_id: UUID
    picture_kind: Literal["dish", "category"]
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    rating: int = Field(ge=1, le=5)
    issues: List[ImageIssue] = []
    note: Optional[str] = Field(None, max_length=200)
    variant: Literal["small", "large"]
    image_version: int = Field(ge=0, le=2**31 - 1)
    image_sha256: Optional[str] = Field(None, pattern=r"^[0-9A-Fa-f]{64}$")
    shown_px: Optional[int] = Field(None, ge=0, le=100_000)
    app_version: Optional[str] = Field(None, max_length=64)

    @field_validator("issues")
    @classmethod
    def _each_issue_once(cls, value):
        return list(dict.fromkeys(value))

    @field_validator("note", "app_version")
    @classmethod
    def _text(cls, value):
        return _storable(value)

    @field_validator("image_sha256")
    @classmethod
    def _lower_hash(cls, value):
        return value.lower() if value else value
