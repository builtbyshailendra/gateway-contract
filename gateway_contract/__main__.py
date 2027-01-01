"""gateway-contract: run real client libraries against an OpenAI-compatible server."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from gateway_contract import fake, report, runner
from gateway_contract.scenarios import SCENARIOS


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="gateway-contract", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="run the clients against a server")
    r.add_argument(
        "--base-url", required=True, help="the base URL that you give the OpenAI client, like http://localhost:11434/v1"
    )
    r.add_argument("--model", required=True)
    r.add_argument("--api-key-env", default="", help="name of the environment variable that holds the key")
    r.add_argument("--name", default="", help="a name for the server in the report")
    r.add_argument("--clients", default=",".join(runner.CLIENTS), help="comma-separated: " + ", ".join(runner.CLIENTS))
    r.add_argument("--calls", default=",".join(SCENARIOS), help="comma-separated: " + ", ".join(SCENARIOS))
    r.add_argument("--repeat", type=int, default=1, help="how often to make each call")
    r.add_argument("--jobs", type=int, default=2, help="how many calls run at the same time")
    r.add_argument("--timeout", type=float, default=300, help="seconds that one call may take")
    r.add_argument("--report", default="gateway-contract.json")

    f = sub.add_parser("fake", help="serve the fake server, with deviations turned on")
    f.add_argument("--port", type=int, default=8090)
    f.add_argument("--deviation", action="append", default=[], choices=sorted(fake.DEVIATIONS))

    d = sub.add_parser("deviations", help="show which client breaks on which deviation, with the fake server")
    d.add_argument("--report", default="deviations.json")
    d.add_argument("--jobs", type=int, default=4)

    fo = sub.add_parser("failover", help="switch providers in the middle of a tool call, with scripted local providers")
    fo.add_argument("--report", default="failover.json")
    fo.add_argument("--repeat", type=int, default=5)

    m = sub.add_parser("render", help="print a saved report as Markdown")
    m.add_argument("report")

    a = p.parse_args(argv)
    if a.command == "run":
        key = os.environ.get(a.api_key_env, "") if a.api_key_env else ""
        rep = runner.run(
            a.base_url,
            a.model,
            key,
            split(a.clients, runner.CLIENTS),
            split(a.calls, SCENARIOS),
            a.repeat,
            a.jobs,
            a.timeout,
            a.name,
        )
        save(rep, a.report)
        emit(report.markdown(rep))
        return 1 if runner.failed(rep) else 0
    if a.command == "fake":
        server = fake.serve("127.0.0.1", a.port, a.deviation)
        print(f"fake server on http://127.0.0.1:{server.server_address[1]}/v1, model {fake.MODEL}", file=sys.stderr)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return 0
    if a.command == "deviations":
        from gateway_contract import deviations

        rep = deviations.run(a.jobs)
        save(rep, a.report)
        emit(deviations.markdown(rep))
        return 0 if deviations.as_expected(rep) else 1
    if a.command == "failover":
        from gateway_contract import failover

        rep = failover.run_all(a.repeat)
        save(rep, a.report)
        emit(failover.markdown(rep))
        return 0 if failover.as_expected(rep) else 1
    if a.command == "render":
        with open(a.report) as fh:
            print(report.markdown(json.load(fh)))
        return 0
    return 2


def split(value: str, known) -> list[str]:
    items = [x.strip() for x in value.split(",") if x.strip()]
    unknown = [x for x in items if x not in known]
    if unknown:
        raise SystemExit(f"unknown: {', '.join(unknown)}")
    return items


def save(rep: dict, path: str):
    with open(path, "w") as fh:
        json.dump(rep, fh, indent=1)
        fh.write("\n")
    print(f"report: {path}", file=sys.stderr)


def emit(md: str):
    print(md)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(md + "\n")


if __name__ == "__main__":
    sys.exit(main())
