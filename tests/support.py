"""Shared test helpers: the conformance kit and a scripted local API server."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
CONFORMANCE_DIR = next(
    folder
    for folder in (PACKAGE_ROOT / "conformance", PACKAGE_ROOT.parent / "conformance")
    if folder.is_dir()
)
TEST_KEY = "rdf_test_" + "A" * 43

PAYMENT_BODY = {
    "id": "6f0b2a8e-3c55-4d43-9a49-2d3f6a9a8a10",
    "order_id": "1042",
    "amount": 1250000,
    "currency": "IRR",
    "amount_toman": 125000,
    "state": "pending",
    "checkout_url": "https://app-stage.radif.me/q/AbCd123456",
    "return_url": "https://shop.example/radif/return?order=1042",
    "description": "Order 1042",
    "created_at": "2026-12-15T10:00:00Z",
    "expires_at": "2026-12-15T10:15:00Z",
    "paid_at": None,
    "reference": None,
}


def load_conformance(name: str) -> Dict[str, Any]:
    """Read one file of the shared conformance kit."""
    with open(CONFORMANCE_DIR / name, encoding="utf-8") as kit_file:
        return json.load(kit_file)


@dataclass
class RecordedRequest:
    """One request the local server received."""

    method: str
    path: str
    headers: Dict[str, str]
    body: bytes


@dataclass
class ScriptedAnswer:
    """What the local server does with one request: answer, drop the connection, stall past the timeout, or cut the body off."""

    status: int = 200
    body: bytes = b""
    drop_connection: bool = False
    stall_seconds: float = 0.0
    headers: Dict[str, str] = field(default_factory=dict)
    cut_off_body: bool = False

    @classmethod
    def payment(cls, status: int = 200, **overrides: Any) -> "ScriptedAnswer":
        return cls(status=status, body=json.dumps({**PAYMENT_BODY, **overrides}).encode("utf-8"))

    @classmethod
    def dropped(cls) -> "ScriptedAnswer":
        return cls(drop_connection=True)

    @classmethod
    def stalled(cls, seconds: float) -> "ScriptedAnswer":
        return cls(stall_seconds=seconds)

    @classmethod
    def cut_off(cls, status: int) -> "ScriptedAnswer":
        return cls(status=status, body=b'{"error":{"code":"service_busy"', cut_off_body=True)

    @classmethod
    def redirect(cls, location: str) -> "ScriptedAnswer":
        return cls(status=302, headers={"Location": location})


@dataclass
class ScriptedServer:
    """A local HTTP server that plays a list of answers in order and records every request."""

    answers: List[ScriptedAnswer]
    requests: List[RecordedRequest] = field(default_factory=list)
    _server: Optional[ThreadingHTTPServer] = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/api/v1"

    def __enter__(self) -> "ScriptedServer":
        script = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                self._play()

            def do_POST(self) -> None:
                self._play()

            def log_message(self, *_: Any) -> None:
                return None

            def _play(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                script.requests.append(RecordedRequest(self.command, self.path, dict(self.headers.items()), body))
                answer = script.answers.pop(0) if script.answers else ScriptedAnswer(status=500)
                if answer.stall_seconds:
                    time.sleep(answer.stall_seconds)
                if answer.drop_connection or answer.stall_seconds:
                    self.close_connection = True
                    return
                self.send_response(answer.status)
                self.send_header("Content-Type", "application/json")
                for name, value in answer.headers.items():
                    self.send_header(name, value)
                promised_length = len(answer.body) * 2 if answer.cut_off_body else len(answer.body)
                self.send_header("Content-Length", str(promised_length))
                self.end_headers()
                self.wfile.write(answer.body)
                if answer.cut_off_body:
                    self.wfile.flush()
                    self.close_connection = True

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        return self

    def __exit__(self, *_: Any) -> None:
        assert self._server is not None
        self._server.shutdown()
        self._server.server_close()
