"""Runs every client on every scenario through the recording proxy."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
from pathlib import Path

from gateway_contract import proxy
from gateway_contract.scenarios import FAIL, PASS, SCENARIOS, WARN, judge

JS = Path(__file__).parent / "clients" / "js"

CLIENTS = {
    "openai-python": {
        "name": "openai (Python)",
        "kind": "python",
        "module": "gateway_contract.clients.openai_python",
        "package": "openai",
    },
    "langchain": {
        "name": "LangChain (Python)",
        "kind": "python",
        "module": "gateway_contract.clients.langchain",
        "package": "langchain-openai",
    },
    "openai-js": {"name": "openai (JavaScript)", "kind": "node", "script": "openai.mjs", "package": "openai"},
    "ai-sdk": {"name": "AI SDK (JavaScript)", "kind": "node", "script": "ai-sdk.mjs", "package": "@ai-sdk/openai-compatible"},
}


def js_dir() -> Path:
    """The JavaScript clients, with their libraries installed once per version of the lock file."""
    lock = (JS / "package-lock.json").read_bytes()
    target = (
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        / "gateway-contract"
        / hashlib.sha256(lock).hexdigest()[:12]
    )
    if not (target / "node_modules").exists():
        target.mkdir(parents=True, exist_ok=True)
        for f in JS.iterdir():
            if f.is_file():
                shutil.copy(f, target / f.name)
        subprocess.run(["npm", "ci", "--no-audit", "--no-fund", "--loglevel=error"], cwd=target, check=True, stdout=sys.stderr)
    return target


def versions(chosen: list[str], node_dir: Path | None) -> dict:
    out = {}
    for key in chosen:
        c = CLIENTS[key]
        if c["kind"] == "python":
            out[key] = metadata.version(c["package"])
        else:
            out[key] = json.loads((node_dir / "node_modules" / c["package"] / "package.json").read_text())["version"]
    return out


def run_case(
    client: str,
    scenario: str,
    attempt: int,
    base: str,
    model: str,
    api_key: str,
    record: proxy.Record,
    node_dir: Path | None,
    timeout: float,
) -> dict:
    case = f"{client}/{scenario}/{attempt}"
    c = CLIENTS[client]
    if c["kind"] == "python":
        argv = [sys.executable, "-m", c["module"], scenario]
    else:
        argv = ["node", str(node_dir / c["script"]), scenario]
    env = {**os.environ, "GC_BASE_URL": base, "GC_MODEL": model, "GC_API_KEY": api_key, "GC_CASE": case}
    started = time.monotonic()
    try:
        done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=timeout, check=False)
        lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
        if lines:
            seen = json.loads(lines[-1])
        else:
            seen = {"error": {"type": "crash", "status": None, "message": (done.stderr or done.stdout).strip()[-600:]}}
    except subprocess.TimeoutExpired:
        seen = {"error": {"type": "timeout", "status": None, "message": f"The client didn't finish in {timeout:.0f} seconds."}}
    seconds = time.monotonic() - started
    exchanges = record.of(case)
    status, detail = judge(scenario, seen, len(exchanges))
    return {
        "client": client,
        "scenario": scenario,
        "attempt": attempt,
        "status": status,
        "detail": detail,
        "seconds": round(seconds, 1),
        "requests": len(exchanges),
        "seen": seen,
        "exchanges": exchanges,
    }


def run(
    base_url: str,
    model: str,
    api_key: str = "",
    clients=None,
    scenarios=None,
    repeat: int = 1,
    jobs: int = 2,
    timeout: float = 300,
    name: str = "",
) -> dict:
    clients = clients or list(CLIENTS)
    scenarios = scenarios or list(SCENARIOS)
    node_dir = js_dir() if any(CLIENTS[c]["kind"] == "node" for c in clients) else None
    record = proxy.Record()
    server = proxy.start(base_url, record)
    base = f"http://127.0.0.1:{server.server_address[1]}/v1"
    cases = [(c, s, a) for a in range(1, repeat + 1) for s in scenarios for c in clients]
    try:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            results = list(pool.map(lambda x: run_case(*x, base, model, api_key, record, node_dir, timeout), cases))
    finally:
        server.shutdown()
    return {
        "server": name or base_url,
        "base_url": base_url,
        "model": model,
        "when": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "repeat": repeat,
        "versions": versions(clients, node_dir),
        "clients": clients,
        "scenarios": scenarios,
        "results": results,
    }


def failed(report: dict) -> bool:
    return any(r["status"] == FAIL for r in report["results"])


__all__ = ["CLIENTS", "FAIL", "PASS", "WARN", "failed", "run"]
