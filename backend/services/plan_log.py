"""One plan run's output, kept in Redis for the developers' view in the dashboard.

capture() records the run's log lines. solver_output() adds the solver's own
progress, which CBC writes straight to the file descriptor, past sys.stdout.
Standard output is recorded only there: the rest of what the planner prints is
working dumps that would bury the run. Keeping this log must never fail or slow
a run.
"""

import json
import logging
import os
import pty
import sys
import threading
import time
import traceback
import tty
from contextlib import contextmanager
from typing import Callable, Optional

from rq import Queue
from rq.job import Job
from rq.registry import StartedJobRegistry

from core.redis_client import PLAN_QUEUE_NAME, get_redis_fast

MAX_LINES = 2000
MAX_CHARS = 400
TTL_SECONDS = 7 * 24 * 3600
_PLAN_JOBS = ("services.plan_worker.run_plan_job", "services.plan_worker.run_auto_next_week_job")


def _key(user_id: str) -> str:
    return f"plan_log:{user_id}"


class _Store:
    def __init__(self, user_id: str):
        self.key = _key(user_id)
        self.lock = threading.Lock()
        try:
            self.redis = get_redis_fast()
            self.redis.delete(self.key)
        except Exception:
            self.redis = None

    def add(self, text: str) -> None:
        text = text.rstrip()
        if not text or self.redis is None:
            return
        try:
            with self.lock:
                size = self.redis.rpush(self.key, json.dumps({"t": round(time.time(), 1), "text": text[:MAX_CHARS]}))
                if size == 1:
                    self.redis.expire(self.key, TTL_SECONDS)
                elif size > MAX_LINES:
                    self.redis.ltrim(self.key, -MAX_LINES, -1)
        except Exception:
            self.redis = None  # not worth a timeout on every further line


class _Handler(logging.Handler):
    def __init__(self, store: _Store):
        super().__init__(logging.INFO)
        self.store = store

    def emit(self, record: logging.LogRecord) -> None:
        if not (record.name.startswith("backend") or record.levelno >= logging.WARNING):
            return
        try:
            self.store.add(f"{record.levelname} {record.name.removeprefix('backend.')}: {record.getMessage()}")
            if record.exc_info:
                for line in "".join(traceback.format_exception(*record.exc_info)).splitlines()[-20:]:
                    self.store.add(line)
        except Exception:
            pass


_current: Optional[_Store] = None  # the run being recorded; a worker runs one at a time


def _write_all(fd: int, data: bytes) -> None:
    while data:
        data = data[os.write(fd, data):]


def _tee_stdout(add: Callable[[str], None]) -> Callable[[], None]:
    """Copy file descriptor 1 to `add` as well as to where it already goes.
    Returns the function that puts it back."""
    try:
        sys.stdout.flush()
        original = os.dup(1)
        # A pseudo-terminal, not a pipe: the solver then writes line by line.
        # Through a pipe it holds its progress back until it has finished.
        read_end, write_end = pty.openpty()
        tty.setraw(write_end)
        os.dup2(write_end, 1)
        os.close(write_end)
    except OSError:
        return lambda: None

    def pump() -> None:
        # Must keep reading whatever happens, or the solver blocks on a full buffer.
        rest = b""
        while True:
            try:
                chunk = os.read(read_end, 4096)
            except OSError:  # Linux reports a closed terminal this way
                break
            if not chunk:
                break
            try:
                _write_all(original, chunk)
            except OSError:
                pass
            *lines, rest = (rest + chunk).split(b"\n")
            for line in lines:
                add(line.decode("utf-8", "replace"))
        add(rest.decode("utf-8", "replace"))
        os.close(read_end)
        os.close(original)

    thread = threading.Thread(target=pump, name="plan-log", daemon=True)
    thread.start()

    def restore() -> None:
        try:
            sys.stdout.flush()
        finally:
            os.dup2(original, 1)  # closes the terminal's last writer, so pump ends
            thread.join(timeout=5)

    return restore


@contextmanager
def capture(user_id: str):
    """Record one plan run for this participant, replacing their last one."""
    global _current
    store = _Store(user_id)
    if store.redis is None:
        yield
        return
    handler = _Handler(store)
    logging.getLogger().addHandler(handler)
    _current = store
    try:
        yield
    except Exception:
        for line in traceback.format_exc().splitlines()[-20:]:
            store.add(line)
        raise
    finally:
        _current = None
        logging.getLogger().removeHandler(handler)


@contextmanager
def solver_output():
    """Also record standard output while the solver runs, if a run is being recorded."""
    if _current is None:
        yield
        return
    restore = _tee_stdout(_current.add)
    try:
        yield
    finally:
        restore()


def read(user_id: str, limit: int = 500) -> list[dict]:
    return [json.loads(raw) for raw in get_redis_fast().lrange(_key(user_id), -limit, -1)]


def started_at(user_id: str) -> Optional[float]:
    first = get_redis_fast().lrange(_key(user_id), 0, 0)
    return json.loads(first[0])["t"] if first else None


def job_state(user_id: str) -> Optional[dict]:
    """Where this participant's plan job is in the queue, or None if it has none."""
    redis = get_redis_fast()
    queue = Queue(PLAN_QUEUE_NAME, connection=redis)
    running = [i.split(":")[0] for i in StartedJobRegistry(queue=queue).get_job_ids()]
    for state, ids in (("running", running), ("queued", queue.job_ids)):
        for position, job_id in enumerate(ids):
            try:
                job = Job.fetch(job_id, connection=redis)
                if job.func_name not in _PLAN_JOBS or job.args[0] != user_id:
                    continue
            except Exception:
                continue
            return {"state": state, "ahead": len(running) + position if state == "queued" else 0}
    return None
