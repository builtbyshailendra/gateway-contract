"""Runs the clients against the fake server, once correct and once with each
deviation, to show which mistake breaks which client library."""

from __future__ import annotations

import time

from gateway_contract import fake, runner
from gateway_contract.runner import CLIENTS
from gateway_contract.scenarios import FAIL, PASS, SCENARIOS, WARN

AFFECTS = {
    "args-object": ["tool", "tool-stream"],
    "no-tool-index": ["tool-stream"],
    "finish-stop": ["tool", "tool-stream"],
    "no-done": ["stream", "tool-stream", "stream-usage"],
    "plain-errors": ["unknown-model", "too-long"],
    "errors-500": ["unknown-model", "too-long"],
    "no-stream-usage": ["stream-usage"],
    "json-content-type": ["stream", "tool-stream", "stream-usage"],
    "args-in-content": ["tool", "tool-stream"],
}
assert set(AFFECTS) == set(fake.DEVIATIONS)


def run(jobs: int = 4) -> dict:
    rows = []
    for deviation in ["none", *fake.DEVIATIONS]:
        server = fake.serve(deviations=() if deviation == "none" else (deviation,))
        try:
            calls = list(SCENARIOS) if deviation == "none" else AFFECTS[deviation]
            rep = runner.run(
                f"http://127.0.0.1:{server.server_address[1]}/v1",
                fake.MODEL,
                scenarios=calls,
                jobs=jobs,
                timeout=120,
                name=f"fake, {deviation}",
            )
        finally:
            server.shutdown()
        rows.append({"deviation": deviation, "report": rep})
    return {
        "when": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "versions": rows[0]["report"]["versions"],
        "clients": list(CLIENTS),
        "rows": rows,
    }


def as_expected(rep: dict) -> bool:
    """The correct fake server must pass every call with every client."""
    clean = rep["rows"][0]
    return clean["deviation"] == "none" and all(r["status"] == PASS for r in clean["report"]["results"])


def markdown(rep: dict) -> str:
    clients = rep["clients"]
    lines = [
        "| The server … | " + " | ".join(f"{CLIENTS[c]['name']} {rep['versions'][c]}" for c in clients) + " |",
        "|---|" + "---|" * len(clients),
    ]
    for row in rep["rows"]:
        d = row["deviation"]
        label = "is correct" if d == "none" else fake.DEVIATIONS[d][0].lower() + fake.DEVIATIONS[d][1:].rstrip(".")
        cells = []
        for c in clients:
            mine = [r for r in row["report"]["results"] if r["client"] == c]
            bad = [r["scenario"] for r in mine if r["status"] == FAIL]
            warn = [r["scenario"] for r in mine if r["status"] == WARN]
            if bad:
                cells.append("breaks: " + ", ".join(bad))
            elif warn:
                cells.append("warns: " + ", ".join(warn))
            else:
                cells.append("works")
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"
