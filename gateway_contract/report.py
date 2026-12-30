"""Writes a report as Markdown."""

from __future__ import annotations

from collections import Counter

from gateway_contract.runner import CLIENTS
from gateway_contract.scenarios import FAIL, PASS, SCENARIOS, WARN

MARK = {PASS: "pass", WARN: "warn", FAIL: "**FAIL**"}


def cell(results: list[dict]) -> str:
    counts = Counter(r["status"] for r in results)
    if len(results) == 1:
        return MARK[results[0]["status"]]
    worst = FAIL if counts[FAIL] else WARN if counts[WARN] else PASS
    if counts[worst] == len(results):
        return f"{MARK[worst]} {len(results)}×"
    return f"{MARK[worst]} {counts[worst]} of {len(results)}"


def markdown(report: dict, details: bool = True) -> str:
    rs = report["results"]
    clients, scenarios = report["clients"], report["scenarios"]
    by = {}
    for r in rs:
        by.setdefault((r["scenario"], r["client"]), []).append(r)
    counts = Counter(r["status"] for r in rs)
    lines = [f"## {report['server']}", ""]
    runs = "once" if report["repeat"] == 1 else f"{report['repeat']} times"
    lines.append(
        f"Model `{report['model']}`. Each call ran {runs}, on {report['when']}. "
        f"{counts[PASS]} passed, {counts[WARN]} warnings, {counts[FAIL]} failed."
    )
    lines.append("")
    head = "| Call | " + " | ".join(f"{CLIENTS[c]['name']} {report['versions'][c]}" for c in clients) + " |"
    lines += [head, "|---|" + "---|" * len(clients)]
    for s in scenarios:
        lines.append(f"| {s} | " + " | ".join(cell(by.get((s, c), [])) for c in clients) + " |")
    lines.append("")
    if not details:
        return "\n".join(lines)
    problems = [r for r in rs if r["status"] != PASS]
    seen = set()
    for r in problems:
        key = (r["client"], r["scenario"], r["detail"])
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"### {r['scenario']} with {CLIENTS[r['client']]['name']}: {r['status']}")
        lines.append("")
        lines.append(f"{SCENARIOS[r['scenario']]} {r['detail']}")
        err = r["seen"].get("error")
        if err and err.get("at"):
            lines.append(f"The library raised `{err['type']}` at `{err['at']}`.")
        if r["exchanges"]:
            last = r["exchanges"][-1]
            lines += [
                "",
                f"The server's answer to the last of {r['requests']} request(s), status {last.get('status')}:",
                "",
                "```",
                last.get("response", "").strip()[:1200],
                "```",
            ]
        lines.append("")
    return "\n".join(lines)
