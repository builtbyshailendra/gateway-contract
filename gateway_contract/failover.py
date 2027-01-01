"""Switching providers in the middle of a tool call.

An application streams a tool call from provider A, A fails, and the application
moves to provider B. This module scripts those failures with two local fake
providers, drives them with the real openai Python client, and compares two
consumers:

safe   Each attempt has its own id and its own buffer. A tool call is used only
       when one attempt delivered all of it: a start with id and name, arguments
       that parse, and finish_reason "tool_calls". Anything less is held with the
       exact reason, and the whole leg is asked again from another provider. Once
       the tool has run, only the answer leg is ever asked again, with the
       tool's result, so the tool cannot run twice.
naive  Keeps one buffer across attempts and appends whatever arrives, takes the
       end of a stream as the end of the call, and after a failure in the answer
       leg starts the turn again from the user's message.

Nothing here reaches a real provider. The faults come from failover_scenarios.json.
"""

from __future__ import annotations

import importlib.metadata
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import openai

from gateway_contract.fake import QuietServer
from gateway_contract.scenarios import TOOL_QUESTION, WEATHER_TOOL

MODEL = "fake-model"
ANSWER = "It is 31 degrees in Pune."
ARGS = '{"city": "Pune"}'
TIMEOUT = 0.5  # seconds the client waits for the next byte
STALL = 1.5
SPEC_PATH = Path(__file__).parent / "failover_scenarios.json"


# ---------------------------------------------------------------- providers


class Provider:
    """A scripted provider. Each request for a leg takes the next fault from that leg's list."""

    def __init__(self, name: str, faults: dict[str, list[str]], transcript: list):
        self.name = name
        self.faults = {leg: list(v) for leg, v in faults.items()}
        self.transcript = transcript
        self.lock = threading.Lock()
        handler = type("ScriptedHandler", (_Handler,), {"provider": self})
        self.server = QuietServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def next_fault(self, leg: str) -> str:
        with self.lock:
            queue = self.faults.get(leg) or []
            return queue.pop(0) if queue else "ok"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class _Handler(BaseHTTPRequestHandler):
    provider: Provider
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        leg = "answer" if any(m.get("role") == "tool" for m in body.get("messages", [])) else "decide"
        fault = self.provider.next_fault(leg)
        entry = {
            "provider": self.provider.name,
            "attempt": self.headers.get("X-Attempt-Id", ""),
            "leg": leg,
            "fault": fault,
            "sent": "",
        }
        self.provider.transcript.append(entry)
        self.entry = entry
        if fault == "refuse":
            data = json.dumps({"error": {"message": "overloaded", "type": "server_error", "code": "overloaded"}}).encode()
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            entry["sent"] = "HTTP 503 " + data.decode()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        call_id = f"call_{self.provider.name}_{len(self.provider.transcript)}"
        role = {"role": "assistant", "content": None}
        head = {"index": 0, "id": call_id, "type": "function", "function": {"name": "get_weather", "arguments": ""}}

        def args(part):
            return {"tool_calls": [{"index": 0, "function": {"arguments": part}}]}

        if leg == "decide":
            script = {
                "ok": [role, {"tool_calls": [head]}, args(ARGS[:12]), args(ARGS[12:]), ("finish", "tool_calls"), "done"],
                "cut_mid_args": [role, {"tool_calls": [head]}, args(ARGS[:12]), "cut"],
                "end_mid_args": [role, {"tool_calls": [head]}, args(ARGS[:12]), "end"],
                # A stream that carries only the rest of someone else's arguments.
                "resume_fragment": [args('ri"}'), ("finish", "tool_calls"), "done"],
                "stall": [role, "stall"],
            }[fault]
        else:
            tool = next(m for m in body["messages"] if m.get("role") == "tool")
            city = json.loads(tool["content"]).get("city")
            words = ANSWER.replace("Pune", str(city)).split(" ")
            ok = [{"role": "assistant", "content": ""}] + [{"content": (" " if i else "") + w} for i, w in enumerate(words)]
            script = {
                "ok": ok + [("finish", "stop"), "done"],
                "stall": [{"role": "assistant", "content": ""}, "stall"],
                "cut_mid_args": ok[:3] + ["cut"],
                "end_mid_args": ok[:3] + ["end"],
            }[fault]
        for step in script:
            if step == "cut":
                self.wfile.flush()
                self.connection.shutdown(socket.SHUT_RDWR)
                self.close_connection = True
                return
            if step == "end":
                self.wfile.write(b"0\r\n\r\n")
                return
            if step == "stall":
                time.sleep(STALL)
                self.close_connection = True
                return
            if step == "done":
                self.raw(b"data: [DONE]\n\n")
                self.wfile.write(b"0\r\n\r\n")
                return
            if isinstance(step, tuple):
                self.event({}, step[1])
            else:
                self.event(step, None)

    def event(self, delta, finish):
        obj = {
            "id": "chatcmpl-" + self.provider.name,
            "object": "chat.completion.chunk",
            "created": 0,
            "model": MODEL,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        self.raw(b"data: " + json.dumps(obj).encode() + b"\n\n")

    def raw(self, data: bytes):
        self.entry["sent"] += data.decode()
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()


# ---------------------------------------------------------------- the tool


class Journal:
    """The fake tool. Every execution is an effect that the outside world would see."""

    def __init__(self):
        self.effects: list[dict] = []

    def get_weather(self, arguments: dict, from_attempts: list[str]) -> str:
        self.effects.append({"arguments": arguments, "from_attempts": from_attempts})
        return json.dumps({"city": arguments.get("city"), "temperature_c": 31})


def valid_args(raw: str):
    """The arguments as an object, or the reason they can't be used."""
    try:
        args = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, f"arguments are not complete JSON ({e.msg} at character {e.pos} of {len(raw)})"
    props = WEATHER_TOOL["function"]["parameters"]
    if not isinstance(args, dict):
        return None, "arguments are not a JSON object"
    missing = [k for k in props.get("required", []) if k not in args]
    extra = [k for k in args if k not in props["properties"]]
    if missing or extra:
        return None, f"arguments don't fit the tool: missing {missing}, unexpected {extra}"
    return args, None


# ---------------------------------------------------------------- consumers


def stream(client, messages, attempt, with_tools):
    """One attempt with the real client. Returns what arrived and how the stream ended."""
    got = {"calls": {}, "text": "", "finish": None, "ended": "normally", "error": None, "events": 0}
    kwargs = (
        {"tools": [WEATHER_TOOL], "tool_choice": {"type": "function", "function": {"name": "get_weather"}}} if with_tools else {}
    )
    try:
        for chunk in client.chat.completions.create(
            model=MODEL, messages=messages, stream=True, extra_headers={"X-Attempt-Id": attempt}, **kwargs
        ):
            got["events"] += 1
            if not chunk.choices:
                continue
            c = chunk.choices[0]
            for tc in c.delta.tool_calls or []:
                slot = got["calls"].setdefault(tc.index or 0, {"id": None, "name": None, "arguments": ""})
                slot["id"] = slot["id"] or tc.id
                if tc.function and tc.function.name:
                    slot["name"] = tc.function.name
                if tc.function and tc.function.arguments:
                    slot["arguments"] += tc.function.arguments
            if c.delta.content:
                got["text"] += c.delta.content
            if c.finish_reason:
                got["finish"] = c.finish_reason
    except openai.APIStatusError as e:
        got.update(ended="refused", error=f"{type(e).__name__}: HTTP {e.status_code}")
    except Exception as e:  # noqa: BLE001 - the client's transport errors are what we record
        got.update(ended="broken", error=type(e).__module__.split(".")[0] + "." + type(e).__name__)
    return got


class Consumer:
    def __init__(self, providers: list[Provider], journal: Journal):
        self.clients = {
            p.name: openai.OpenAI(base_url=p.base_url, api_key="unused", max_retries=0, timeout=TIMEOUT) for p in providers
        }
        self.order = [p.name for p in providers]
        self.journal = journal
        self.holds: list[dict] = []
        self.attempts = 0
        self.first_failure: float | None = None

    def attempt_id(self, leg, provider):
        self.attempts += 1
        return f"turn1-{leg}-{self.attempts}-{provider}"

    def hold(self, attempt, provider, reason):
        if self.first_failure is None:
            self.first_failure = time.monotonic()
        self.holds.append({"attempt": attempt, "provider": provider, "reason": reason})


class SafeConsumer(Consumer):
    def leg(self, leg, messages, start):
        """Ask for one leg, trying each provider once, starting with the one that last worked."""
        order = self.order[self.order.index(start) :] + self.order[: self.order.index(start)]
        for name in order:
            attempt = self.attempt_id(leg, name)
            got = stream(self.clients[name], messages, attempt, leg == "decide")
            reason = self.problem(leg, got)
            if reason:
                self.hold(attempt, name, reason)
                continue
            return name, attempt, got
        return None, None, None

    @staticmethod
    def problem(leg, got):
        if got["ended"] != "normally":
            kept = sum(len(c["arguments"]) for c in got["calls"].values())
            return f"{got['error']} after {got['events']} events; {kept} characters of arguments from this attempt discarded"
        if leg == "decide":
            if got["finish"] != "tool_calls":
                return f"stream ended without finish_reason tool_calls (got {got['finish']!r}); treated as cut off"
            for c in got["calls"].values():
                if not c["id"] or not c["name"]:
                    return "arguments for a tool call this attempt never started (no id or name); not joined to any other attempt"
                _, why = valid_args(c["arguments"])
                if why:
                    return why
            if len(got["calls"]) != 1:
                return f"{len(got['calls'])} tool calls where one was forced"
        elif got["finish"] != "stop" or not got["text"]:
            return f"answer stream ended without finish_reason stop (got {got['finish']!r})"
        return None

    def run(self):
        messages = [{"role": "user", "content": TOOL_QUESTION}]
        name, attempt, got = self.leg("decide", messages, self.order[0])
        if not got:
            return {"outcome": "unavailable", "answer": None}
        call = got["calls"][0]
        args, _ = valid_args(call["arguments"])
        result = self.journal.get_weather(args, [attempt])
        messages += [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": call["id"], "type": "function", "function": {"name": call["name"], "arguments": call["arguments"]}}
                ],
            },
            {"role": "tool", "tool_call_id": call["id"], "content": result},
        ]
        # From here on the tool has run: only the answer is ever asked again.
        name, attempt, got = self.leg("answer", messages, name)
        if not got:
            return {"outcome": "unavailable", "answer": None}
        return {"outcome": "complete", "answer": got["text"]}


class NaiveConsumer(Consumer):
    def run(self, restarts=0):
        messages = [{"role": "user", "content": TOOL_QUESTION}]
        buffer = {"id": None, "name": None, "arguments": ""}
        attempts = []
        for name in self.order:
            attempt = self.attempt_id("decide", name)
            attempts.append(attempt)
            got = stream(self.clients[name], messages, attempt, True)
            for c in got["calls"].values():  # one buffer for every attempt
                buffer["id"] = buffer["id"] or c["id"]
                buffer["name"] = buffer["name"] or c["name"]
                buffer["arguments"] += c["arguments"]
            if got["ended"] == "normally":
                break
            self.hold(attempt, name, got["error"] or "")
        try:
            args = json.loads(buffer["arguments"])
        except json.JSONDecodeError as e:
            return {"outcome": "malformed", "answer": None, "error": f"JSONDecodeError: {e.msg}"}
        result = self.journal.get_weather(args, attempts)
        messages += [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": buffer["id"] or "call_0",
                        "type": "function",
                        "function": {"name": buffer["name"] or "get_weather", "arguments": buffer["arguments"]},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": buffer["id"] or "call_0", "content": result},
        ]
        for name in self.order:
            attempt = self.attempt_id("answer", name)
            got = stream(self.clients[name], messages, attempt, False)
            if got["ended"] == "normally":
                return {"outcome": "complete", "answer": got["text"]}
            self.hold(attempt, name, got["error"] or "")
            if restarts == 0 and name != self.order[-1]:
                # Start the turn again on the next provider, from the user's message.
                self.order = self.order[1:] + self.order[:1]
                return self.run(restarts + 1)
        return {"outcome": "unavailable", "answer": None}


# ---------------------------------------------------------------- measuring


def run_scenario(scenario: dict) -> dict:
    out = {}
    for kind, cls in (("safe", SafeConsumer), ("naive", NaiveConsumer)):
        transcript: list = []
        faults = scenario.get("faults", {})
        providers = [Provider(n, faults.get(n, {}), transcript) for n in ("A", "B")]
        journal = Journal()
        consumer = cls(providers, journal)
        start = time.monotonic()
        try:
            result = consumer.run()
            end = time.monotonic()
        finally:
            for p in providers:
                p.close()
        recover = None if consumer.first_failure is None or result["outcome"] != "complete" else end - consumer.first_failure
        out[kind] = {
            **result,
            "effects": journal.effects,
            "holds": consumer.holds,
            "transcript": transcript,
            "seconds": round(end - start, 3),
            "recover_seconds": None if recover is None else round(recover, 3),
        }
    return out


def verdict(r: dict, intended: dict) -> str:
    """complete / duplicate effect / malformed / unavailable, as the application would see it."""
    wrong = [e for e in r["effects"] if e["arguments"] != intended["arguments"]]
    if wrong or r["outcome"] == "malformed":
        return "malformed"
    if len(r["effects"]) > 1:
        return "duplicate effect"
    if r["outcome"] == "complete" and len(r["effects"]) == 1:
        return "complete"
    return "unavailable"


def transport() -> str:
    for name in ("httpx2", "httpx"):
        try:
            return f"{name} {importlib.metadata.version(name)}"
        except importlib.metadata.PackageNotFoundError:
            continue
    return "unknown"


def run_all(repeat: int = 5) -> dict:
    spec = json.loads(SPEC_PATH.read_text())
    report = {"openai": openai.__version__, "transport": transport(), "timeout_s": TIMEOUT, "repeat": repeat, "scenarios": []}
    for s in spec["scenarios"]:
        runs = [run_scenario(s) for _ in range(repeat)]
        row = {"id": s["id"], "point": s["point"], "why": s.get("why", "")}
        for kind in ("safe", "naive"):
            verdicts = [verdict(r[kind], spec["intended"]) for r in runs]
            times = sorted(r[kind]["recover_seconds"] for r in runs if r[kind]["recover_seconds"] is not None)
            turns = sorted(r[kind]["seconds"] for r in runs)
            first = runs[0][kind]
            row[kind] = {
                "verdicts": sorted(set(verdicts)),
                "effects": max(len(r[kind]["effects"]) for r in runs),
                "recover_ms_median": round(times[len(times) // 2] * 1000) if times else None,
                "turn_ms_median": round(turns[len(turns) // 2] * 1000),
                "holds": first["holds"],
                "answer": first["answer"],
                "error": first.get("error"),
                "effect_args": [e["arguments"] for e in first["effects"]],
                "transcript": first["transcript"],
            }
        report["scenarios"].append(row)
    return report


def markdown(report: dict) -> str:
    lines = [
        "| Failure point | Keeps attempts apart | Joins whatever arrives | Tool runs (apart / joined) | Apart: switch after the failure | Apart: whole turn |",
        "|---|---|---|---|---|---|",
    ]
    for s in report["scenarios"]:
        ms = s["safe"]["recover_ms_median"]
        lines.append(
            f"| {s['point']} | {', '.join(s['safe']['verdicts'])} | {', '.join(s['naive']['verdicts'])} | "
            f"{s['safe']['effects']} / {s['naive']['effects']} | {'—' if ms is None else f'{ms} ms'} | "
            f"{s['safe']['turn_ms_median']} ms |"
        )
    return "\n".join(lines) + "\n"


def sdk_signals(report: dict) -> list[dict]:
    """What the openai client raised for each fault, from the safe consumer's holds."""
    seen = {}
    for s in report["scenarios"]:
        for h, t in zip(s["safe"]["holds"], [t for t in s["safe"]["transcript"] if t["fault"] != "ok"]):
            seen.setdefault(t["fault"], h["reason"])
    return [{"fault": k, "client_saw": v} for k, v in seen.items()]


def as_expected(report: dict) -> bool:
    """The safe consumer meets every expectation in failover_scenarios.json."""
    want = json.loads(SPEC_PATH.read_text())["expected_safe"]
    table = {"complete": "complete", "unavailable": "unavailable"}
    return all(
        s["safe"]["verdicts"] == [table[want[s["id"]]["outcome"]]] and s["safe"]["effects"] == want[s["id"]]["effects"]
        for s in report["scenarios"]
    )


def write_demo(report: dict, path: str) -> None:
    """The data behind docs/failover.html: each attempt's stream, the tool journal and what the app saw."""
    keep = []
    for s in report["scenarios"]:
        row = {"id": s["id"], "point": s["point"], "why": s["why"]}
        for kind in ("safe", "naive"):
            k = s[kind]
            row[kind] = {
                "verdict": k["verdicts"][0],
                "answer": k["answer"],
                "error": k["error"],
                "holds": k["holds"],
                "effects": k["effect_args"],
                "transcript": k["transcript"],
                "recover_ms": k["recover_ms_median"],
                "turn_ms": k["turn_ms_median"],
            }
        keep.append(row)
    Path(path).write_text(
        "window.FAILOVER = "
        + json.dumps(
            {"openai": report["openai"], "transport": report["transport"], "timeout_s": report["timeout_s"], "scenarios": keep}
        )
        + ";\n"
    )
