"""SODIET See reading: parser parity with see_flt, prices, image prep, retries,
and the output contract the dashboard and approval depend on."""

import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from see_reading import client, pipeline
from see_reading.image import prepare_for_model
from see_reading.parser import parse_reading
from see_reading.prices import cost_usd
from see_reading import prompt

# Copied from see_flt and not committed (this repository is public); the tests
# that need it skip when it is absent.
_FIXTURE = Path(__file__).parent / "fixtures" / "see_contract.json"
CONTRACT = json.loads(_FIXTURE.read_text(encoding="utf-8")) if _FIXTURE.exists() else {"readings": [], "costs": []}


@pytest.fixture(autouse=True)
def _stand_in_prompt(monkeypatch, tmp_path):
    """Use the real prompt where it is installed, a stand-in elsewhere."""
    if prompt.prompt_version() is None:
        path = tmp_path / "prompt.json"
        path.write_text(json.dumps({"prompt_version": "test", "system_prompt": "s", "user_text": "u", "response_schema": {}}))
        monkeypatch.setenv("SEE_PROMPT_FILE", str(path))
        prompt.load_prompt.cache_clear()
    yield
    prompt.load_prompt.cache_clear()


@pytest.mark.parametrize("case", CONTRACT["readings"])
def test_parser_matches_see_flt(case):
    assert parse_reading(case["content"]) == {"status": case["status"], "items": case["items"]}


@pytest.mark.parametrize("case", CONTRACT["costs"])
def test_cost_matches_see_flt(case):
    assert cost_usd(case["model"], case["prompt"], case["cached"], case["completion"]) == case["cost_usd"]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="see_flt contract not installed")
def test_request_matches_see_flt():
    expected = CONTRACT["openai_request"]
    body = client.request_body(b"jpeg", "gpt-6-luna")
    assert CONTRACT["prompt_version"] == prompt.prompt_version()
    for key in ("model", "reasoning_effort", "max_completion_tokens", "response_format"):
        assert body[key] == expected[key]
    assert body["messages"][0] == expected["messages"][0]
    assert "temperature" not in body


def test_image_is_resized_rotated_and_stripped():
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees
    exif[0x010F] = "CameraMaker"
    source = io.BytesIO()
    Image.new("RGB", (4000, 2000)).save(source, "JPEG", exif=exif, icc_profile=b"profile")

    out = Image.open(io.BytesIO(prepare_for_model(source.getvalue())))
    assert out.size == (640, 1280)
    assert dict(out.getexif()) == {}
    assert "icc_profile" not in out.info


def _reply(content=None, refusal=None):
    return httpx.Response(200, json={
        "model": "gpt-6-luna",
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        "choices": [{"message": {"content": content, "refusal": refusal}, "finish_reason": "stop"}],
    })


def _run(monkeypatch, outcomes):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    calls, waits = [], []

    def handler(request):
        outcome = outcomes[len(calls)]
        calls.append(request)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    try:
        reading = client.read_meal(b"x", sleep=waits.append, transport=httpx.MockTransport(handler))
    except client.ReadingError as exc:
        reading = exc.reading
    return reading, len(calls), waits


def test_retries_timeouts_and_malformed_replies(monkeypatch):
    good = _reply('{"no_food": true, "items": []}')
    reading, calls, waits = _run(monkeypatch, [httpx.ReadTimeout("slow"), _reply("nonsense"), good])
    assert (reading.status, reading.error, calls, waits) == ("no_food", None, 3, [2, 4])
    assert reading.prompt_tokens == 20  # both billed replies


def test_gives_up_after_three_retries(monkeypatch):
    reading, calls, waits = _run(monkeypatch, [_reply("nonsense")] * 4)
    assert (reading.error, calls, waits) == ("bad_json", 4, [2, 4, 8])


@pytest.mark.parametrize("outcome,error", [(_reply(refusal="no"), "refused"), (httpx.Response(401), "http_401")])
def test_never_retries_refusal_or_auth(monkeypatch, outcome, error):
    reading, calls, waits = _run(monkeypatch, [outcome])
    assert (reading.error, calls, waits) == (error, 1, [])


def _item(grams):
    return {
        "name": "idli", "confidence": 0.99, "point_x": 0.5, "point_y": 0.5, "unit": "piece",
        "quantity": 3.0, "grams": grams, "kcal_100g": 130.0, "protein_100g": 4.0,
        "carbs_100g": 27.0, "fat_100g": 0.4, "alternates": [],
    }


@pytest.mark.parametrize("weight,expected", [(50.0, 3.0), (None, None)])
def test_output_shape_and_portion_weight_rule(monkeypatch, weight, expected):
    from food_id_agent.schemas import MatchCandidate, MatchDecision, PipelineOutput

    candidate = MatchCandidate(
        recipe_code="A1", recipe_name="Idli", recipe_category=None, recipe_description=None,
        recipe_weight_g=None, energy_kcal=None, portion=None,
    )

    async def fake_match(image, foods):
        return [MatchDecision(food_id=foods[0].id, status="accepted", matched=candidate,
                              match_confidence=0.9, reasoning="", candidates_considered=[candidate])]

    monkeypatch.setattr(pipeline, "_match", fake_match)
    monkeypatch.setattr(pipeline, "_portion_weights", lambda codes: {"A1": weight} if weight else {})
    reading = client.Reading(model="gpt-6-luna", items=[_item(150.0)])
    food = pipeline.build_output(b"x", reading)["foods"][0]

    assert food["grams"] == 150.0
    if expected is None:
        assert food["quantity"] is None
    else:
        assert food["quantity"]["serving_multiplier"] == expected
        assert food["quantity"]["quantity_g"] == food["quantity"]["quantity_g_max"] == 150.0
        assert food["quantity"]["quantity_confidence"] == "medium"
        assert food["quantity"]["quantity_method"] == "vision_grams"
    # Everything but the new quantity_method still reads as a PipelineOutput.
    output = pipeline.build_output(b"x", reading)
    if output["foods"][0]["quantity"]:
        output["foods"][0]["quantity"]["quantity_method"] = "serving_multiplier"
    PipelineOutput.model_validate(output)
