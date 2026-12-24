"""The one model call, with the request see_flt sends: reasoning_effort none,
max_completion_tokens, no temperature, no image detail."""

import base64
import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

import httpx

from see_reading.parser import parse_reading
from see_reading.prompt import load_prompt

logger = logging.getLogger("backend.see_reading.client")

DEFAULT_MODEL = "gpt-6-luna"
MAX_OUTPUT_TOKENS = 2000
TIMEOUT_SECONDS = 45.0
RETRY_DELAYS = (2, 4, 8)


def model_name() -> str:
    return os.environ.get("SEE_READING_MODEL") or DEFAULT_MODEL


@dataclass
class Reading:
    """What was asked and answered, filled in even when the reading fails."""

    model: str
    status: Optional[str] = None
    items: Optional[list] = None
    raw_reply: Optional[str] = None
    prompt_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    latency_ms: Optional[int] = None
    error: Optional[str] = None


class ReadingError(RuntimeError):
    def __init__(self, reading: Reading):
        super().__init__(f"Photo reading failed: {reading.error}")
        self.reading = reading


def request_body(jpeg: bytes, model: str) -> dict:
    prompt = load_prompt()
    url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
    return {
        "model": model,
        "reasoning_effort": "none",
        "max_completion_tokens": MAX_OUTPUT_TOKENS,
        "response_format": {"type": "json_schema", "json_schema": prompt["response_schema"]},
        "messages": [
            {"role": "system", "content": prompt["system_prompt"]},
            {"role": "user", "content": [
                {"type": "text", "text": prompt["user_text"]},
                {"type": "image_url", "image_url": {"url": url}},
            ]},
        ],
    }


def _add(a: Optional[int], b) -> Optional[int]:
    return a if not isinstance(b, int) else (a or 0) + b


def _attempt(http: httpx.Client, body: dict, key: str, reading: Reading) -> bool:
    """One request. Returns True if it is worth retrying."""
    base = os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"
    started = time.monotonic()
    try:
        resp = http.post(f"{base}/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
    except httpx.TimeoutException:
        reading.error = "timeout"
        return True
    except httpx.HTTPError as exc:
        reading.error = f"network: {type(exc).__name__}"
        return False
    finally:
        reading.latency_ms = int((time.monotonic() - started) * 1000)

    reading.raw_reply = resp.text
    if resp.status_code != 200:
        reading.error = f"http_{resp.status_code}"
        return False
    try:
        data = resp.json()
        choice = data["choices"][0]
        message = choice["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        reading.error = "bad_json"
        return True

    # Retries are billed too, so token counts add up across attempts.
    usage = data.get("usage") or {}
    reading.model = data.get("model") or reading.model
    reading.prompt_tokens = _add(reading.prompt_tokens, usage.get("prompt_tokens"))
    reading.cached_tokens = _add(reading.cached_tokens, (usage.get("prompt_tokens_details") or {}).get("cached_tokens"))
    reading.completion_tokens = _add(reading.completion_tokens, usage.get("completion_tokens"))

    if message.get("refusal") or choice.get("finish_reason") == "content_filter":
        reading.error = "refused"
        return False
    content = message.get("content")
    parsed = parse_reading(content if isinstance(content, str) else "")
    if parsed["status"] == "bad_json":
        reading.error = "bad_json"
        return True
    reading.status, reading.items, reading.error = parsed["status"], parsed["items"], None
    return False


def read_meal(jpeg: bytes, *, sleep=time.sleep, transport=None) -> Reading:
    model = model_name()
    reading = Reading(model=model)
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        reading.error = "OPENAI_API_KEY is not set"
        raise ReadingError(reading)

    try:
        body = request_body(jpeg, model)
    except (OSError, ValueError, KeyError):
        reading.error = "the reading prompt file is missing or invalid"
        raise ReadingError(reading)
    with httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport) as http:
        for delay in (*RETRY_DELAYS, None):
            retry = _attempt(http, body, key, reading)
            if reading.error is None:
                return reading
            if not retry or delay is None:
                break
            logger.warning("Reading failed (%s), retrying in %ss", reading.error, delay)
            sleep(delay)
    raise ReadingError(reading)
