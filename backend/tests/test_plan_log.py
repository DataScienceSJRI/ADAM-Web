"""The developers' log of a plan run."""

import logging
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from core.auth import get_current_user
from core.roles import get_current_role
from main import app
from services import plan_log


class _Redis:
    def __init__(self):
        self.lists = {}

    def delete(self, key):
        self.lists.pop(key, None)

    def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value.encode())
        return len(self.lists[key])

    def expire(self, key, seconds):
        pass

    def ltrim(self, key, start, _end):
        self.lists[key] = self.lists[key][start:]

    def lrange(self, key, start, _end):
        return self.lists.get(key, [])[start:]


@pytest.fixture
def redis(monkeypatch):
    fake = _Redis()
    monkeypatch.setattr(plan_log, "get_redis_fast", lambda: fake)
    return fake


def _texts(user="A001"):
    return [line["text"] for line in plan_log.read(user)]


def test_a_run_records_logs_and_what_the_solver_prints(redis):
    logger = logging.getLogger("backend.services.lp_optimizer")
    logger.setLevel(logging.INFO)
    with plan_log.capture("A001"):
        logger.info("LP solver started")
        logging.getLogger("httpx").warning("kept: a warning")
        os.write(1, b"a working dump outside the solver\n")
        with plan_log.solver_output():
            os.write(1, b"written straight to the descriptor\n")
            # CBC is a child process writing to the descriptor it inherits.
            subprocess.run([sys.executable, "-c", "print('Cbc0010I After 100 nodes')"], check=True)

    texts = _texts()
    assert "INFO services.lp_optimizer: LP solver started" in texts
    assert "written straight to the descriptor" in texts and "Cbc0010I After 100 nodes" in texts
    assert any("kept: a warning" in t for t in texts)
    assert not any("working dump" in t for t in texts)

    logger.info("after the run")
    with plan_log.solver_output():
        os.write(1, b"after the run\n")
    assert not any("after the run" in t for t in _texts())


def test_a_crash_is_recorded_and_still_raised(redis):
    with pytest.raises(ZeroDivisionError):
        with plan_log.capture("A001"):
            1 / 0
    assert any("ZeroDivisionError" in t for t in _texts())


def test_a_new_run_replaces_the_last_and_the_log_is_bounded(redis, monkeypatch):
    monkeypatch.setattr(plan_log, "MAX_LINES", 3)
    for run in ("first", "second"):
        with plan_log.capture("A001"), plan_log.solver_output():
            os.write(1, "".join(f"{run} {i}\n" for i in range(5)).encode())
    assert _texts() == ["second 2", "second 3", "second 4"]


def test_the_plan_still_runs_without_redis(monkeypatch):
    def down():
        raise ConnectionError("down")

    monkeypatch.setattr(plan_log, "get_redis_fast", down)
    ran = []
    with plan_log.capture("A001"), plan_log.solver_output():
        ran.append(True)
    assert ran == [True]


def test_only_admins_read_the_log(redis, monkeypatch):
    class _Sessions:
        def __getattr__(self, _name):
            return lambda *a, **k: self

        data = [{"plan_status": "optimizing"}]

        def execute(self):
            return self

    monkeypatch.setattr("routers.v2_app.get_supabase", lambda: _Sessions())
    monkeypatch.setattr(plan_log, "job_state", lambda _user: {"state": "running", "ahead": 0})
    with plan_log.capture("A001"), plan_log.solver_output():
        os.write(1, b"working\n")
    app.dependency_overrides[get_current_user] = lambda: "someone"
    client = TestClient(app)
    try:
        app.dependency_overrides[get_current_role] = lambda: "coordinator"
        assert client.get("/api/v2/plan/log?user_id=A001").status_code == 403

        app.dependency_overrides[get_current_role] = lambda: "admin"
        body = client.get("/api/v2/plan/log?user_id=A001").json()
    finally:
        app.dependency_overrides.clear()
    assert body["plan_status"] == "optimizing" and body["job"]["state"] == "running"
    assert [line["text"] for line in body["lines"]] == ["working"] and body["log_available"] is True
    assert body["started_at"] == body["lines"][0]["t"]
