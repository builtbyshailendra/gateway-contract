"""A small OpenAI-compatible server with fixed answers.

It answers like a correct server does. Each deviation turns on one mistake
that servers make, so that the effect on each client library can be shown
without a real model.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "fake-model"
TEXT = "Hello from the fake server."
CITY = "Pune"
CONTEXT_WINDOW = 4096  # in "tokens", counted as words

DEVIATIONS = {
    "args-object": "Tool call arguments come as a JSON object, not as a string.",
    "no-tool-index": "Streamed tool call parts have no index.",
    "finish-stop": "A tool call ends with finish_reason stop, not tool_calls.",
    "no-done": "A stream ends without data: [DONE].",
    "plain-errors": "Errors come as plain text, not as an OpenAI error object.",
    "errors-500": "An unknown model or a too long prompt gets status 500, not 404 or 400.",
    "no-stream-usage": "A stream has no token counts, although the client asked for them.",
    "json-content-type": "A stream is sent with Content-Type application/json.",
    "args-in-content": "The model writes the tool call as text in content, not in tool_calls.",
}


class QuietServer(ThreadingHTTPServer):
    """Doesn't print a trace when a client closes its connection early."""

    def handle_error(self, request, client_address):
        import sys

        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    deviations: frozenset[str] = frozenset()
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep test output clean
        pass

    def has(self, name: str) -> bool:
        return name in self.deviations

    def do_GET(self):
        if self.path.rstrip("/") == "/v1/models":
            self.send_json(200, {"object": "list", "data": [{"id": MODEL, "object": "model", "created": 0, "owned_by": "fake"}]})
        else:
            self.send_error_body(404, "not_found", f"No route {self.path}")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self.send_error_body(400, "invalid_request_error", "Body is not JSON")
        if self.path.rstrip("/") != "/v1/chat/completions":
            return self.send_error_body(404, "not_found", f"No route {self.path}")
        if body.get("model") != MODEL:
            status = 500 if self.has("errors-500") else 404
            return self.send_error_body(status, "model_not_found", f"The model {body.get('model')!r} does not exist")
        words = sum(len(str(m.get("content") or "").split()) for m in body.get("messages", []))
        if words > CONTEXT_WINDOW:
            status = 500 if self.has("errors-500") else 400
            return self.send_error_body(
                status,
                "context_length_exceeded",
                f"This model's maximum context length is {CONTEXT_WINDOW} tokens, but the messages have {words}.",
            )
        message, finish = self.answer(body)
        usage = {"prompt_tokens": max(words, 1), "completion_tokens": 7, "total_tokens": max(words, 1) + 7}
        if body.get("stream"):
            return self.stream(body, message, finish, usage)
        self.send_json(
            200,
            {
                "id": "chatcmpl-fake",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": MODEL,
                "choices": [{"index": 0, "message": message, "finish_reason": finish, "logprobs": None}],
                "usage": usage,
            },
        )

    def answer(self, body):
        tools = body.get("tools") or []
        choice = body.get("tool_choice")
        wants_tool = bool(tools) and choice != "none"
        fmt = body.get("response_format") or {}
        if wants_tool:
            name = tools[0]["function"]["name"]
            args = {"city": CITY}
            if self.has("args-in-content"):
                return {"role": "assistant", "content": json.dumps({"name": name, "arguments": args})}, "stop"
            arguments = args if self.has("args-object") else json.dumps(args)
            call = {"id": "call_fake", "type": "function", "function": {"name": name, "arguments": arguments}}
            return {"role": "assistant", "content": None, "tool_calls": [call]}, "stop" if self.has(
                "finish-stop"
            ) else "tool_calls"
        if fmt.get("type") in ("json_schema", "json_object"):
            return {"role": "assistant", "content": json.dumps({"city": CITY, "temperature_c": 21})}, "stop"
        return {"role": "assistant", "content": TEXT}, "stop"

    def stream(self, body, message, finish, usage):
        self.send_response(200)
        ctype = "application/json" if self.has("json-content-type") else "text/event-stream"
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        base = {"id": "chatcmpl-fake", "object": "chat.completion.chunk", "created": int(time.time()), "model": MODEL}

        def chunk(delta, finish_reason=None, **extra):
            self.write_event(
                {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason, "logprobs": None}], **extra}
            )

        chunk({"role": "assistant", "content": ""})
        if message.get("tool_calls"):
            call = message["tool_calls"][0]
            arguments = call["function"]["arguments"]
            head = {"id": call["id"], "type": "function", "function": {"name": call["function"]["name"], "arguments": ""}}
            if not self.has("no-tool-index"):
                head["index"] = 0
            chunk({"tool_calls": [head]})
            if isinstance(arguments, str):
                parts = [arguments[: len(arguments) // 2], arguments[len(arguments) // 2 :]]
            else:
                parts = [arguments]
            for part in parts:
                piece = {"function": {"arguments": part}}
                if not self.has("no-tool-index"):
                    piece["index"] = 0
                chunk({"tool_calls": [piece]})
        else:
            text = message["content"]
            for word in text.split(" "):
                chunk({"content": word if word == text.split(" ")[0] else " " + word})
        chunk({}, finish)
        options = body.get("stream_options") or {}
        if options.get("include_usage") and not self.has("no-stream-usage"):
            self.write_event({**base, "choices": [], "usage": usage})
        if not self.has("no-done"):
            self.write_raw(b"data: [DONE]\n\n")
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def write_event(self, obj):
        self.write_raw(b"data: " + json.dumps(obj).encode() + b"\n\n")

    def write_raw(self, data: bytes):
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()

    def send_json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error_body(self, status, code, message):
        if self.has("plain-errors"):
            data = message.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        kind = "invalid_request_error" if status < 500 else "server_error"
        self.send_json(status, {"error": {"message": message, "type": kind, "param": None, "code": code}})


def serve(host="127.0.0.1", port=0, deviations=()):
    unknown = set(deviations) - set(DEVIATIONS)
    if unknown:
        raise ValueError(f"unknown deviations: {', '.join(sorted(unknown))}")
    handler = type("FakeHandler", (Handler,), {"deviations": frozenset(deviations)})
    server = QuietServer((host, port), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server
