"""Each client is a small program that makes the scenario's call with one
client library, the way an application would, and prints what it saw as one
line of JSON. It reads GC_BASE_URL, GC_MODEL, GC_API_KEY and GC_CASE."""

import json
import os
import sys
import traceback


def settings():
    return {
        "base_url": os.environ["GC_BASE_URL"],
        "model": os.environ["GC_MODEL"],
        "api_key": os.environ.get("GC_API_KEY") or "gateway-contract",
        "headers": {"X-Contract-Case": os.environ.get("GC_CASE", "")},
    }


def main(run):
    scenario = sys.argv[1]
    try:
        seen = run(scenario, settings())
    except Exception as exc:  # noqa: BLE001 - the point is to report what the library raised
        seen = {"error": error_of(exc)}
    print(json.dumps(seen, default=str))


def error_of(exc: BaseException) -> dict:
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    response = getattr(exc, "response", None)
    if status is None and response is not None:
        status = getattr(response, "status_code", None)
    if status is None and exc.__cause__ is not None:
        inner = error_of(exc.__cause__)
        if inner.get("status"):
            status = inner["status"]
    message = getattr(exc, "message", None) or str(exc)
    where = traceback.extract_tb(exc.__traceback__)
    return {
        "type": f"{type(exc).__module__}.{type(exc).__qualname__}",
        "status": status if isinstance(status, int) else None,
        "message": message,
        "at": f"{where[-1].filename.split('site-packages/')[-1]}:{where[-1].lineno}" if where else "",
    }
