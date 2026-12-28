"""One-way Alertmanager webhook relay from platform network to investigator.

Allows Alertmanager to stay exclusively on the platform network so the
investigator (on investigator_net) cannot reach Alertmanager's unauthenticated
read/write API on port 9093. This relay exposes no Alertmanager endpoints and
accepts only POST /webhook/alertmanager (plus GET /health).
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TARGET_URL = os.environ.get("ALERT_TARGET_URL", "http://investigator:8088/webhook/alertmanager")
WEBHOOK_TOKEN = os.environ.get("WEBHOOK_TOKEN", "")
PORT = int(os.environ.get("ALERT_RELAY_PORT", "8094"))
MAX_BODY_BYTES = int(os.environ.get("ALERT_RELAY_MAX_BODY", str(1024 * 1024)))
TIMEOUT_SECONDS = float(os.environ.get("ALERT_RELAY_TIMEOUT", "10"))


def make_handler(target_url: str = TARGET_URL) -> type[BaseHTTPRequestHandler]:
    class RelayHandler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send_json(200, b'{"status":"ok"}')
                return
            self._send_json(403, b'{"detail":"forbidden"}')

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/webhook/alertmanager":
                self._send_json(403, b'{"detail":"forbidden"}')
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, b'{"detail":"invalid content-length"}')
                return
            if length < 0 or length > MAX_BODY_BYTES:
                self._send_json(413, b'{"detail":"payload too large"}')
                return
            body = self.rfile.read(length) if length else b"{}"
            try:
                json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, b'{"detail":"invalid json"}')
                return
            req = urllib.request.Request(
                target_url,
                data=body,
                headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {WEBHOOK_TOKEN}"} if WEBHOOK_TOKEN else {})},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
                    resp_body = resp.read()
                    self._send_json(resp.status, resp_body or b"{}")
            except urllib.error.HTTPError as e:
                err_body = e.read() or json.dumps({"detail": str(e)}).encode("utf-8")
                self._send_json(e.code, err_body)
            except Exception as e:
                err_body = json.dumps({"detail": f"relay upstream error: {e}"}).encode("utf-8")
                self._send_json(502, err_body)

        def do_PUT(self) -> None:  # noqa: N802
            self._send_json(403, b'{"detail":"forbidden"}')

        def do_DELETE(self) -> None:  # noqa: N802
            self._send_json(403, b'{"detail":"forbidden"}')

        def do_PATCH(self) -> None:  # noqa: N802
            self._send_json(403, b'{"detail":"forbidden"}')

        def log_message(self, format: str, *args: object) -> None:
            return

    return RelayHandler


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), make_handler(TARGET_URL))
    print(f"alert-relay listening on :{PORT} -> {TARGET_URL}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
