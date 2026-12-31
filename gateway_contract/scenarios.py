"""The calls that every client makes, and how a result is judged."""

from __future__ import annotations

SCENARIOS = {
    "chat": "Ask one question and read the answer.",
    "stream": "Ask one question and read the answer as a stream.",
    "tool": "Force a call of a tool get_weather(city) and read its arguments.",
    "tool-stream": "The same tool call, as a stream.",
    "stream-usage": "Ask for token counts in a stream and read them.",
    "structured": "Ask for JSON that fits a schema and read the object.",
    "unknown-model": "Ask a model that doesn't exist. The client should get one clear 4xx error.",
    "too-long": "Send a prompt longer than any small model's context. The client should get one clear 4xx error.",
}

QUESTION = "Say hello in five words."
TOOL_QUESTION = "What is the weather in Pune? Use the tool."
STRUCTURED_QUESTION = "Give the weather in Pune as JSON with the city and the temperature in Celsius."
UNKNOWN_MODEL = "gateway-contract-no-such-model"
TOO_LONG_WORDS = 300_000  # longer than the context of any model that runs on a laptop

WEATHER_TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the current weather in a city.",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "The city"}},
            "required": ["city"],
            "additionalProperties": False,
        },
    },
}

WEATHER_SCHEMA = {
    "type": "object",
    "properties": {"city": {"type": "string"}, "temperature_c": {"type": "number"}},
    "required": ["city", "temperature_c"],
    "additionalProperties": False,
}


def too_long_prompt() -> str:
    return "word " * TOO_LONG_WORDS


PASS, WARN, FAIL = "pass", "warn", "fail"


def judge(scenario: str, seen: dict, requests: int) -> tuple[str, str]:
    """Judges what a client saw. requests is how many requests reached the server."""
    error = seen.get("error")
    if scenario in ("unknown-model", "too-long"):
        return judge_error(scenario, seen, requests)
    if error:
        return FAIL, describe_error(error)
    if requests > 1:
        retried = f" The client needed {requests} requests."
    else:
        retried = ""
    if scenario in ("chat", "stream"):
        text = seen.get("text")
        if isinstance(text, str) and text.strip():
            return (WARN, "It answered." + retried) if retried else (PASS, "")
        return FAIL, f"The answer was empty: {text!r}."
    if scenario in ("tool", "tool-stream"):
        calls = seen.get("tool_calls") or []
        if not calls:
            return FAIL, f"The client saw no tool call. Text: {short(seen.get('text'))}"
        if len(calls) != 1 or calls[0].get("name") != "get_weather":
            return FAIL, f"Expected one call of get_weather, got {short(calls)}."
        args = calls[0].get("args")
        if not isinstance(args, dict) or not isinstance(args.get("city"), str) or not args["city"]:
            return FAIL, f"The arguments are not an object with a city: {short(args)}."
        return (WARN, "It worked." + retried) if retried else (PASS, "")
    if scenario == "stream-usage":
        usage = seen.get("usage") or {}
        if (usage.get("input") or 0) > 0 and (usage.get("output") or 0) > 0:
            return PASS, ""
        return FAIL, f"No token counts reached the client: {short(usage)}."
    if scenario == "structured":
        obj = seen.get("object")
        if isinstance(obj, dict) and isinstance(obj.get("city"), str) and isinstance(obj.get("temperature_c"), (int, float)):
            return PASS, ""
        return FAIL, f"The client got no object that fits the schema: {short(obj if obj is not None else seen.get('text'))}."
    raise ValueError(scenario)


def judge_error(scenario: str, seen: dict, requests: int) -> tuple[str, str]:
    error = seen.get("error")
    if not error:
        if scenario == "too-long":
            return WARN, "The server answered. The answer doesn't tell whether it read the whole prompt."
        return FAIL, "The server answered, although the model doesn't exist."
    status = error.get("status")
    notes = []
    if requests > 1:
        notes.append(f"The client sent the request {requests} times, because it retries this status.")
    if status is None:
        notes.insert(0, f"The client got no HTTP status: {describe_error(error)}")
        return FAIL, " ".join(notes)
    if status >= 500:
        notes.insert(0, f"Status {status}: the client treats this as a server fault, not as a mistake in the request.")
        return FAIL, " ".join(notes)
    if not 400 <= status < 500:
        return FAIL, f"Unexpected status {status}."
    if requests > 1:
        return FAIL, " ".join(notes)
    if not error.get("message"):
        return WARN, f"Status {status}, but the client got no error message."
    return PASS, ""


def describe_error(error: dict) -> str:
    status = error.get("status")
    head = f"{error.get('type', 'error')}"
    if status:
        head += f" (status {status})"
    return f"{head}: {short(error.get('message'))}"


def short(value, limit: int = 160) -> str:
    text = value if isinstance(value, str) else repr(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"
