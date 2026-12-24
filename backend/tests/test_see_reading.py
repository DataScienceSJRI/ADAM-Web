"""What the phone sends back from the model: parser parity with see_flt, the gi
field ADAM adds, and prices."""

import json
from pathlib import Path

import pytest

from see_reading.parser import parse_item, parse_reading
from see_reading.prices import cost_usd

# Copied from see_flt and not committed (this repository is public); the tests
# that need it are empty when it is absent.
_FIXTURE = Path(__file__).parent / "fixtures" / "see_contract.json"
CONTRACT = json.loads(_FIXTURE.read_text(encoding="utf-8")) if _FIXTURE.exists() else {"readings": [], "costs": []}


@pytest.mark.parametrize("case", CONTRACT["readings"])
def test_parser_matches_see_flt(case):
    assert parse_reading(case["content"]) == {"status": case["status"], "items": case["items"]}


@pytest.mark.parametrize("case", CONTRACT["costs"])
def test_cost_matches_see_flt(case):
    assert cost_usd(case["model"], case["prompt"], case["cached"], case["completion"]) == case["cost_usd"]


@pytest.mark.parametrize("sent,kept", [(70, 70.0), (None, None), (-1, None), (500, None)])
def test_gi_is_kept_when_plausible(sent, kept):
    assert parse_item({"name": "idli", "gi": sent})["gi"] == kept


def test_an_item_without_gi_or_name():
    assert "gi" not in parse_item({"name": "idli"})
    assert parse_item({"name": " "}) is None
