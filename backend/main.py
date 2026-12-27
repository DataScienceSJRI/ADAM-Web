import os
import time
import logging
import threading
from contextlib import asynccontextmanager
from dotenv import load_dotenv
from pathlib import Path
load_dotenv(Path(__file__).parent / ".env")

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from routers import auth, profile, plan, daily, reaction, recall, activity, recipes, notifications, kpi, users, feedback, weight, preferences, whatsapp_router, status_dashboard, outside_food, low_cal_options, v2_app, v2_reading, image_feedback
from services import recipe_search
from services.food_rules import FilterError

_log_handlers: list[logging.Handler] = [logging.StreamHandler()]
_log_file = os.getenv("BACKEND_LOG_FILE")
if _log_file:
    _log_handlers.append(logging.FileHandler(_log_file))

logging.basicConfig(
    format="[%(asctime)s] %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
    handlers=_log_handlers,
)
logger = logging.getLogger("backend")

_tags_metadata = [
    {
        "name": "auth",
        "description": "Login, logout, token refresh. All other endpoints require `Authorization: Bearer <access_token>`.",
    },
    {
        "name": "user",
        "description": "Read and update the authenticated user's profile (age, weight, diet type, meal times).",
    },
    {
        "name": "plan",
        "description": "Generate a 7-day personalised meal plan, view daily meals, and request food swaps (pre-approved or on-demand).",
    },
    {
        "name": "reaction",
        "description": "Like or dislike a meal combination. Used to personalise future plans.",
    },
    {
        "name": "recall",
        "description": "Log what the user actually ate (as planned, something different, or skipped). Supports text and photo logging.",
    },
    {
        "name": "activity",
        "description": "Log and view physical activity entries.",
    },
    {
        "name": "recipes",
        "description": "Browse and search the recipe catalogue. Use `/recipes/search?q=` for plain-text search.",
    },
    {
        "name": "notifications",
        "description": "Register/remove device tokens and send push notifications. "
                       "`POST /send-reminders` is cron-protected (X-Cron-Secret header) and sends meal-logging reminders "
                       "to users whose preferred meal time falls within the configured window. "
                       "`POST /send-missed-slot` (same protection, same cadence) sends WhatsApp missed-slot "
                       "messages for occasions still unlogged past their escalation time.",
    },
    {
        "name": "whatsapp",
        "description": "WhatsApp notification channel (WAHA). Coordinators link/unlink a participant's phone via "
                       "`POST /link` and `DELETE /link/{user_id}`; `POST /webhook` receives inbound WAHA events "
                       "(activation via #HELLOADAM, static status commands) and is protected by an X-Webhook-Secret header.",
    },
]

_root_path = os.environ.get("ROOT_PATH", "")

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    recipe_search.start()
    yield


app = FastAPI(
    lifespan=_lifespan,
    title="ADAM API",
    version="1.1.0",
    root_path=_root_path,
    description="""
## ADAM — Advancing Diabetes Management

This API powers the ADAM mobile app. It handles authentication, meal plan generation,
daily meal viewing, food swaps, diet recall logging, activity tracking, and push notifications.

### Authentication
All endpoints (except `/auth/login`, `/auth/token`, `/auth/refresh`) require a Bearer token.

Get a token from `POST /auth/login`, then click **Authorize** at the top and paste it.

### Image Uploads
Meal photos are uploaded **directly to Supabase Storage** by the Flutter app.
Pass the resulting public URL to `POST /recall/image`.

### Typical Flutter App Flow
1. `POST /auth/login` → store `access_token` + `refresh_token`
2. `GET /plan/daily` → display today's meals
3. `POST /recall/log` → user confirms they ate as planned
4. `GET /plan/replacements` → show swap options
5. `POST /plan/replacements/request` → confirm a food swap
6. `POST /plan/reaction` → like / dislike a meal
7. `POST /activity/log` → log physical activity
""",
    openapi_tags=_tags_metadata,
)

_raw = os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000")
_origins = [o.strip() for o in _raw.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class PrivateNetworkAccessMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        if request.headers.get("Access-Control-Request-Private-Network"):
            response.headers["Access-Control-Allow-Private-Network"] = "true"
        return response

class RequestTimingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        t0 = time.time()
        response = await call_next(request)
        logger.info("%s %s %s [%.2fs]", request.method, request.url.path, response.status_code, time.time() - t0)
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    WINDOW_SECONDS = 60
    DEFAULT_LIMIT = 300       # generous: normal use across several open dashboard tabs stays well under this
    STATUS_LIMIT = 60         # /status/* is public (token-gated only, no Supabase auth) -- tighter
    _MAX_TRACKED_KEYS = 20_000  # opportunistic cleanup threshold, not a hard cap

    def __init__(self, app):
        super().__init__(app)
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, str, int], int] = {}

    def _bucket_for(self, path: str) -> tuple[str, int]:
        if path == f"{V1}/status" or path.startswith(f"{V1}/status/"):
            return "status", self.STATUS_LIMIT
        return "default", self.DEFAULT_LIMIT

    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        window = int(time.time() // self.WINDOW_SECONDS)
        bucket, limit = self._bucket_for(request.url.path)
        key = (client_ip, bucket, window)

        with self._lock:
            if len(self._counts) > self._MAX_TRACKED_KEYS:
                self._counts = {k: v for k, v in self._counts.items() if k[2] >= window - 1}
            count = self._counts.get(key, 0) + 1
            self._counts[key] = count

        if count > limit:
            return JSONResponse(
                {"detail": "Rate limit exceeded. Please slow down."},
                status_code=429,
                headers={"Retry-After": str(self.WINDOW_SECONDS)},
            )
        return await call_next(request)


app.add_middleware(PrivateNetworkAccessMiddleware)
app.add_middleware(RequestTimingMiddleware)
app.add_middleware(RateLimitMiddleware)

@app.exception_handler(FilterError)
async def _filter_not_applied(request: Request, exc: FilterError):
    logger.error("Filter not applied on %s: %s", request.url.path, exc)
    return JSONResponse(
        {"detail": "We could not check this against your diet and allergies. Please try again later."},
        status_code=503,
    )


V1 = "/api/v1"

app.include_router(auth.router,          prefix=V1)
app.include_router(profile.router,       prefix=V1)
app.include_router(plan.router,          prefix=V1)
app.include_router(daily.router,         prefix=V1)
app.include_router(reaction.router,      prefix=V1)
app.include_router(recall.router,        prefix=V1)
app.include_router(activity.router,      prefix=V1)
app.include_router(recipes.router,       prefix=V1)
app.include_router(notifications.router, prefix=V1)
app.include_router(kpi.router,           prefix=V1)
app.include_router(users.router,         prefix=V1)
app.include_router(feedback.router,      prefix=V1)
app.include_router(weight.router,        prefix=V1)
app.include_router(preferences.router,   prefix=V1)
app.include_router(whatsapp_router.router, prefix=V1)
app.include_router(status_dashboard.router, prefix=V1)
app.include_router(outside_food.router,  prefix=V1)
app.include_router(low_cal_options.router, prefix=V1)

V2 = "/api/v2"

app.include_router(v2_app.router,        prefix=V2)
app.include_router(v2_reading.router,    prefix=V2)
app.include_router(image_feedback.router, prefix=V2)


@app.get("/health")
def health():
    from core.supabase import get_supabase
    try:
        get_supabase().table("Recipe").select("Recipe_Code").limit(1).execute()
        db = "ok"
    except Exception as exc:
        logger.error("Health check: Supabase unreachable: %s", exc)
        db = "unreachable"
    return {"status": "ok" if db == "ok" else "degraded", "db": db}
