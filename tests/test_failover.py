"""Switching providers in the middle of a tool call, with the real openai client against scripted local streams."""

import json
from pathlib import Path

import pytest

from gateway_contract import failover

SPEC = json.loads((Path(failover.__file__).parent / "failover_scenarios.json").read_text())
INTENDED = SPEC["intended"]


@pytest.fixture(scope="module")
def results():
    return {s["id"]: failover.run_scenario(s) for s in SPEC["scenarios"]}


@pytest.mark.parametrize("sid", [s["id"] for s in SPEC["scenarios"]])
def test_safe_consumer_meets_expectation(results, sid):
    got = results[sid]["safe"]
    want = SPEC["expected_safe"][sid]
    assert got["outcome"] == want["outcome"], got["holds"]
    assert len(got["effects"]) == want["effects"]
    for e in got["effects"]:
        assert e["arguments"] == INTENDED["arguments"]


def test_safe_consumer_never_joins_attempts(results):
    for sid, r in results.items():
        for e in r["safe"]["effects"]:
            assert len(e["from_attempts"]) == 1, sid


def test_every_hold_names_the_attempt_and_the_reason(results):
    for sid, r in results.items():
        for h in r["safe"]["holds"]:
            assert h["attempt"] and h["provider"] and h["reason"], (sid, h)


def test_tool_runs_once_when_the_answer_times_out(results):
    r = results["stall-after-tool"]
    assert len(r["safe"]["effects"]) == 1
    assert len(r["naive"]["effects"]) == 2  # the naive consumer asks again from the start


def test_control_catches_the_splicing_consumer(results):
    naive = results["control-splice"]["naive"]
    assert [e["arguments"] for e in naive["effects"]] == [{"city": "Puri"}]
    safe = results["control-splice"]["safe"]
    assert safe["effects"] == []
    assert any("never started" in h["reason"] for h in safe["holds"])


def test_clean_looking_end_is_not_taken_as_finished(results):
    holds = results["end-mid-args"]["safe"]["holds"]
    assert any("finish_reason" in h["reason"] for h in holds)


def test_attempt_ids_reach_the_providers(results):
    for sid, r in results.items():
        ids = [t["attempt"] for t in r["safe"]["transcript"]]
        assert len(ids) == len(set(ids)), sid
