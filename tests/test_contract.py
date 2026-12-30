import json
import urllib.request
from pathlib import Path

import pytest

from gateway_contract import fake, proxy, runner, scenarios
from gateway_contract.scenarios import FAIL, PASS, WARN, judge


def test_js_scenarios_match_python():
    path = Path(scenarios.__file__).parent / "clients" / "js" / "scenarios.json"
    js = json.loads(path.read_text())
    assert js == {
        "question": scenarios.QUESTION,
        "toolQuestion": scenarios.TOOL_QUESTION,
        "structuredQuestion": scenarios.STRUCTURED_QUESTION,
        "unknownModel": scenarios.UNKNOWN_MODEL,
        "tooLongWords": scenarios.TOO_LONG_WORDS,
        "weatherTool": scenarios.WEATHER_TOOL,
        "weatherSchema": scenarios.WEATHER_SCHEMA,
    }


@pytest.mark.parametrize(
    "scenario,seen,requests,want",
    [
        ("chat", {"text": "hi"}, 1, PASS),
        ("chat", {"text": ""}, 1, FAIL),
        ("chat", {"text": "hi"}, 2, WARN),
        ("chat", {"error": {"type": "x", "status": 500, "message": "m"}}, 3, FAIL),
        ("tool", {"tool_calls": [{"name": "get_weather", "args": {"city": "Pune"}}]}, 1, PASS),
        ("tool", {"tool_calls": [{"name": "get_weather", "args": '{"city": "Pune"}'}]}, 1, FAIL),
        ("tool", {"tool_calls": [], "text": "it is sunny"}, 1, FAIL),
        ("stream-usage", {"usage": {"input": 5, "output": 3}}, 1, PASS),
        ("stream-usage", {"usage": None}, 1, FAIL),
        ("structured", {"object": {"city": "Pune", "temperature_c": 21}}, 1, PASS),
        ("structured", {"object": {"city": "Pune"}}, 1, FAIL),
        ("unknown-model", {"error": {"type": "x", "status": 404, "message": "no"}}, 1, PASS),
        ("unknown-model", {"error": {"type": "x", "status": 404, "message": "no"}}, 3, FAIL),
        ("unknown-model", {"error": {"type": "x", "status": 500, "message": "no"}}, 3, FAIL),
        ("unknown-model", {"text": "hello"}, 1, FAIL),
        ("too-long", {"text": "hello"}, 1, WARN),
        ("too-long", {"error": {"type": "x", "status": 400, "message": ""}}, 1, WARN),
    ],
)
def test_judge(scenario, seen, requests, want):
    assert judge(scenario, seen, requests)[0] == want


def test_proxy_maps_base_path_and_records():
    server = fake.serve()
    record = proxy.Record()
    front = proxy.start(f"http://127.0.0.1:{server.server_address[1]}/v1", record)
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{front.server_address[1]}/v1/models", headers={"X-Contract-Case": "c"})
        with urllib.request.urlopen(req) as resp:
            assert json.load(resp)["data"][0]["id"] == fake.MODEL
        (ex,) = record.of("c")
        assert ex["path"] == "/v1/models" and ex["status"] == 200
    finally:
        front.shutdown()
        server.shutdown()


def test_every_client_passes_every_call_on_the_correct_fake():
    server = fake.serve()
    try:
        rep = runner.run(f"http://127.0.0.1:{server.server_address[1]}/v1", fake.MODEL, jobs=4, timeout=120)
    finally:
        server.shutdown()
    bad = [(r["client"], r["scenario"], r["detail"]) for r in rep["results"] if r["status"] != PASS]
    assert not bad
    assert len(rep["results"]) == len(runner.CLIENTS) * len(scenarios.SCENARIOS)


def test_a_500_is_retried_and_fails():
    server = fake.serve(deviations=("errors-500",))
    try:
        rep = runner.run(
            f"http://127.0.0.1:{server.server_address[1]}/v1",
            fake.MODEL,
            clients=["openai-python"],
            scenarios=["unknown-model"],
            timeout=120,
        )
    finally:
        server.shutdown()
    (r,) = rep["results"]
    assert r["status"] == FAIL and r["requests"] == 3
