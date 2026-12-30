"""A proxy between the clients and the server. It passes everything through
unchanged and keeps a short record of each exchange, so that a failure comes
with the bytes that caused it, and retries can be counted."""

from __future__ import annotations

import http.client
import threading
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

KEEP = 1500  # bytes of each body to keep
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "proxy-connection", "upgrade", "te", "trailer"}


class QuietServer(ThreadingHTTPServer):
    """Doesn't print a trace when a client closes its connection early."""

    def handle_error(self, request, client_address):
        import sys

        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class Record:
    def __init__(self):
        self.lock = threading.Lock()
        self.exchanges: dict[str, list[dict]] = defaultdict(list)

    def add(self, case: str, exchange: dict):
        with self.lock:
            self.exchanges[case].append(exchange)

    def of(self, case: str) -> list[dict]:
        with self.lock:
            return list(self.exchanges.get(case, []))


def clip(data: bytes) -> str:
    text = data.decode("utf-8", "replace")
    if len(text) > KEEP:
        text = text[: KEEP // 2] + f"\n… {len(text) - KEEP} more characters …\n" + text[-KEEP // 2 :]
    return text


def start(target: str, record: Record, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    up = urlsplit(target)
    base_path = up.path.rstrip("/")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            self.forward()

        def do_POST(self):
            self.forward()

        def forward(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            case = self.headers.get("X-Contract-Case", "")
            # The clients talk to <proxy>/v1, which stands for the server's base URL.
            path = self.path
            if path == "/v1" or path.startswith("/v1/"):
                path = base_path + path[3:]
            headers = {
                k: v for k, v in self.headers.items() if k.lower() not in HOP and k.lower() not in ("host", "x-contract-case")
            }
            conn_type = http.client.HTTPSConnection if up.scheme == "https" else http.client.HTTPConnection
            exchange = {"method": self.command, "path": path, "request": clip(body)}
            try:
                conn = conn_type(up.hostname, up.port, timeout=600)
                conn.request(self.command, path, body=body, headers=headers)
                resp = conn.getresponse()
            except OSError as exc:
                exchange.update(status=None, response=f"proxy could not reach the server: {exc}")
                record.add(case, exchange)
                self.send_response(502)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(resp.status, resp.reason)
            kept_headers = []
            for k, v in resp.getheaders():
                if k.lower() not in HOP:
                    self.send_header(k, v)
                    kept_headers.append(f"{k}: {v}")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            seen = bytearray()
            exchange.update(status=resp.status, headers=kept_headers)
            try:
                while True:
                    piece = resp.read1(65536)
                    if not piece:
                        break
                    if len(seen) < 64 * 1024:
                        seen += piece
                    self.wfile.write(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
                    self.wfile.flush()
                # Record before the last bytes, so that the exchange is there once the client has its answer.
                exchange["response"] = clip(bytes(seen))
                record.add(case, exchange)
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except OSError as exc:
                if "response" not in exchange:
                    exchange["response"] = clip(bytes(seen) + f"\n[connection broke: {exc}]".encode())
                    record.add(case, exchange)
            finally:
                conn.close()

    server = QuietServer((host, port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
