"""Verify alert-relay forwards only POST /webhook/alertmanager and blocks Alertmanager API paths."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from scripts.alert_relay import make_handler


def test_alert_relay_blocks_alertmanager_api_and_forwards_webhook():
    received: list[dict[str, object]] = []

    class Sink(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            n = int(self.headers.get("Content-Length", "0"))
            received.append({"path": self.path, "body": json.loads(self.rfile.read(n))})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"accepted":true}')

        def log_message(self, format: str, *args: object) -> None:
            return

    sink = ThreadingHTTPServer(("127.0.0.1", 0), Sink)
    sink_port = sink.server_address[1]
    relay = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(f"http://127.0.0.1:{sink_port}/webhook/alertmanager"))
    relay_port = relay.server_address[1]
    t_sink = threading.Thread(target=sink.serve_forever, daemon=True)
    t_relay = threading.Thread(target=relay.serve_forever, daemon=True)
    t_sink.start()
    t_relay.start()
    try:
        for method, path in [
            ("GET", "/api/v2/alerts"),
            ("POST", "/api/v2/alerts"),
            ("POST", "/api/v2/silences"),
            ("DELETE", "/api/v2/silence/abc"),
            ("PUT", "/webhook/alertmanager"),
        ]:
            req = urllib.request.Request(
                f"http://127.0.0.1:{relay_port}{path}",
                data=b"{}" if method in {"POST", "PUT"} else None,
                headers={"Content-Type": "application/json"},
                method=method,
            )
            try:
                with urllib.request.urlopen(req, timeout=3):
                    raise AssertionError(f"{method} {path} should be blocked")
            except urllib.error.HTTPError as e:
                assert e.code == 403, (method, path, e.code)

        # Valid webhook forwards once.
        req = urllib.request.Request(
            f"http://127.0.0.1:{relay_port}/webhook/alertmanager",
            data=b'{"alerts":[{"labels":{"alertname":"TestAlert"}}]}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            assert resp.status == 200
            assert json.loads(resp.read()) == {"accepted": True}
        assert len(received) == 1
        assert received[0]["path"] == "/webhook/alertmanager"
    finally:
        relay.shutdown()
        sink.shutdown()
        relay.server_close()
        sink.server_close()
