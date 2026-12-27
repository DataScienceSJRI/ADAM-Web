"""Every route, three ways: without a login, as a participant, and on an empty
database. A new route is picked up automatically, so it cannot ship without a
login or a role check by accident.
"""
import sys
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

import core.supabase
import main
from core.auth import get_current_user
from core.roles import get_current_role
from tests.fake_db import FakeDB

# Reachable without a login, on purpose.
PUBLIC = {
    "GET /health",
    "GET /api/v2/meta",
    "POST /api/v1/auth/login",
    "POST /api/v1/auth/token",
    "POST /api/v1/auth/refresh",
    "POST /api/v1/whatsapp/webhook",  # checks its own shared secret
}

# What a participant may call. Anything not listed must answer 403, so adding a
# route means deciding here who it is for.
PARTICIPANT = {
    "GET /api/v1/activity", "POST /api/v1/activity/log", "GET /api/v1/activity/options",
    "DELETE /api/v1/activity/{activity_id}", "PUT /api/v1/activity/{activity_id}",
    "POST /api/v1/auth/logout", "GET /api/v1/kpi",
    "GET /api/v1/low-cal-options", "GET /api/v1/low-cal-options/user", "GET /api/v1/low-cal-options/{recipe_code}",
    "DELETE /api/v1/notifications/device-token", "POST /api/v1/notifications/register-token",
    "POST /api/v1/notifications/test-push",
    "GET /api/v1/outside-foods", "GET /api/v1/outside-foods/cuisine-types", "POST /api/v1/outside-foods/swap",
    "DELETE /api/v1/plan", "GET /api/v1/plan/daily", "GET /api/v1/plan/status",
    "DELETE /api/v1/plan/reaction", "GET /api/v1/plan/reaction", "POST /api/v1/plan/reaction",
    "POST /api/v1/plan/reaction/card", "DELETE /api/v1/plan/reaction/recipe", "POST /api/v1/plan/reaction/recipe",
    "DELETE /api/v1/plan/reaction/web", "GET /api/v1/plan/reaction/web", "POST /api/v1/plan/reaction/web",
    "GET /api/v1/plan/replacements", "POST /api/v1/plan/replacements/request",
    "GET /api/v1/preferences", "POST /api/v1/preferences", "POST /api/v1/preferences/bulk",
    "GET /api/v1/preferences/options", "PUT /api/v1/preferences/{preference_id}",
    "GET /api/v1/recall", "POST /api/v1/recall/image", "POST /api/v1/recall/log", "GET /api/v1/recall/pending",
    "DELETE /api/v1/recall/{recall_id}", "PUT /api/v1/recall/{recall_id}", "POST /api/v1/recall/{recall_id}/identify",
    "GET /api/v1/recipes", "GET /api/v1/recipes/dislike", "GET /api/v1/recipes/like", "GET /api/v1/recipes/search",
    "GET /api/v1/recipes/{recipe_code}", "POST /api/v1/recipes/{recipe_code}/dislike",
    "GET /api/v1/recipes/{recipe_code}/ingredients", "POST /api/v1/recipes/{recipe_code}/like",
    "DELETE /api/v1/recipes/{recipe_code}/reaction", "GET /api/v1/recipes/{recipe_code}/unit",
    "GET /api/v1/user/profile", "PUT /api/v1/user/profile", "GET /api/v1/users/me/role",
    "POST /api/v1/weight/log", "GET /api/v1/weight/logs",
    "DELETE /api/v1/weight/logs/{log_id}", "PATCH /api/v1/weight/logs/{log_id}",
    "GET /api/v2/changes", "GET /api/v2/kpi/light", "GET /api/v2/kpi/logging-days", "GET /api/v2/meta",
    "GET /api/v2/outside-foods/cuisine-types",
    "GET /api/v2/plan/replacements", "POST /api/v2/plan/replacements/request",
    "GET /api/v2/reading/config", "GET /api/v2/recall", "POST /api/v2/recall/image",
    "PUT /api/v2/recall/{recall_id}/items",
    "GET /api/v2/recipes", "GET /api/v2/recipes/categories", "GET /api/v2/recipes/search",
    "GET /api/v2/recipes/{recipe_code}/facts",
    "GET /health",
}

# These talk to the sign-in service, which the fake database does not imitate.
NEEDS_AUTH_SERVICE = {"POST /api/v1/auth/login", "POST /api/v1/auth/token", "POST /api/v1/auth/refresh"}

# Server errors known today. Strict: once one is fixed, remove it from here.
KNOWN_500 = {
    ("participant", "PUT /api/v1/recall/{recall_id}"): "unknown log entry crashes instead of 404",
    ("admin", "PUT /api/v1/recall/{recall_id}"): "unknown log entry crashes instead of 404",
    ("participant", "POST /api/v1/recall/{recall_id}/identify"): "unknown log entry crashes instead of 404",
    ("admin", "POST /api/v1/recall/{recall_id}/identify"): "unknown log entry crashes instead of 404",
    ("admin", "PATCH /api/v1/recall/coordinator/{recall_id}"): "unknown log entry crashes instead of 404",
}

_SPEC = main.app.openapi()


def _sample(schema):
    """The smallest valid value for a schema, so a request gets past validation."""
    if "$ref" in schema:
        return _sample(_SPEC["components"]["schemas"][schema["$ref"].split("/")[-1]])
    if "anyOf" in schema:
        return _sample([s for s in schema["anyOf"] if s.get("type") != "null"][0])
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        return {k: _sample(v) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        return [_sample(schema.get("items", {}))]
    if kind == "integer":
        return max(1, schema.get("minimum", 1))
    if kind == "number":
        return 1.0
    if kind == "boolean":
        return True
    return "2026-01-01"


def _routes():
    for path, operations in _SPEC["paths"].items():
        for method, operation in operations.items():
            url, params = path, {}
            for p in operation.get("parameters", []):
                if p["in"] == "path":
                    url = url.replace("{%s}" % p["name"], "nope")
                elif p["in"] == "query" and p.get("required"):
                    params[p["name"]] = _sample(p["schema"])
            content = operation.get("requestBody", {}).get("content", {}).get("application/json")
            body = _sample(content["schema"]) if content else {}
            yield f"{method.upper()} {path}", (method.upper(), url, params, body)


ROUTES = dict(_routes())


@pytest.fixture
def call(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(core.supabase, "_client", None, raising=False)
    monkeypatch.setattr(core.supabase, "_new_client", lambda: db)
    monkeypatch.setattr(core.supabase, "create_client", lambda *a, **k: db)
    for name, module in list(sys.modules.items()):
        if name.startswith(("routers", "services", "core")):
            for attribute in ("get_redis", "get_redis_fast"):
                if hasattr(module, attribute):
                    monkeypatch.setattr(module, attribute, lambda *a, **k: MagicMock())
    for limit in ("DEFAULT_LIMIT", "STATUS_LIMIT"):
        monkeypatch.setattr(main.RateLimitMiddleware, limit, 10**9)
    # An address of its own: these hundreds of requests must not use up the
    # rate limit of the other tests' client.
    client = TestClient(main.app, raise_server_exceptions=False, client=("route-sweep", 50000))

    def send(route, user=None, role=None):
        main.app.dependency_overrides.clear()
        if user:
            main.app.dependency_overrides[get_current_user] = lambda: user
        if role:
            main.app.dependency_overrides[get_current_role] = lambda: role
        method, url, params, body = ROUTES[route]
        return client.request(method, url, params=params, json=body)

    yield send
    main.app.dependency_overrides.clear()


def test_the_lists_name_real_routes():
    assert not (PUBLIC | PARTICIPANT) - set(ROUTES)


@pytest.mark.parametrize("route", sorted(set(ROUTES) - PUBLIC))
def test_a_login_is_needed(call, route):
    assert call(route).status_code in (401, 403)


@pytest.mark.parametrize("route", sorted(set(ROUTES) - NEEDS_AUTH_SERVICE - {"POST /api/v1/auth/logout"}))
def test_a_participant_reaches_only_participant_routes(call, route):
    status = call(route, user="P001", role="participant").status_code
    if route not in PARTICIPANT and route not in PUBLIC:
        assert status == 403


def _on_empty_database():
    for who in ("participant", "admin"):
        for route in sorted(set(ROUTES) - NEEDS_AUTH_SERVICE):
            reason = KNOWN_500.get((who, route))
            marks = [pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)] if reason else []
            yield pytest.param(who, route, marks=marks, id=f"{who} {route}")


@pytest.mark.parametrize("who,route", _on_empty_database())
def test_nothing_there_is_not_a_server_error(call, who, route):
    user = "P001" if who == "participant" else "admin@x.test"
    response = call(route, user=user, role=who)
    # 503 is a deliberate "this service is not set up here".
    assert response.status_code < 500 or response.status_code == 503
