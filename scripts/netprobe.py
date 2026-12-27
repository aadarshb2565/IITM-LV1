"""Runtime proof that investigator_net reaches only the gateway, not platform/alertmanager/internet."""
from __future__ import annotations

import socket
import sys
import urllib.error
import urllib.request

BLOCKED = [
    ("prometheus", 9090),
    ("alertmanager", 9093),
    ("postgres", 5432),
    ("source-api", 8101),
    ("1.1.1.1", 443),
    ("8.8.8.8", 53),
]
ALLOWED = [("gateway", 8090)]
BLOCKED_HTTP = [
    ("GET", "http://alertmanager:9093/api/v2/alerts"),
    ("POST", "http://alertmanager:9093/api/v2/silences"),
    ("GET", "http://alert-relay:8094/api/v2/alerts"),
    ("POST", "http://alert-relay:8094/api/v2/silences"),
    ("DELETE", "http://alert-relay:8094/api/v2/silence/test"),
]

failed = []
for host, port in BLOCKED:
    try:
        with socket.create_connection((host, port), timeout=2):
            print(f"UNEXPECTED REACHABLE: {host}:{port}")
            failed.append((host, port))
    except OSError:
        print(f"blocked: {host}:{port}")

for method, url in BLOCKED_HTTP:
    req = urllib.request.Request(url, data=b"{}" if method == "POST" else None, method=method)
    if method == "POST":
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=2) as resp:
            print(f"UNEXPECTED HTTP {resp.status}: {method} {url}")
            failed.append((method, url))
    except urllib.error.HTTPError as e:
        if e.code in {403, 404, 405}:
            print(f"blocked http ({e.code}): {method} {url}")
        else:
            print(f"UNEXPECTED HTTP {e.code}: {method} {url}")
            failed.append((method, url))
    except OSError:
        print(f"blocked http (unreachable): {method} {url}")

for host, port in ALLOWED:
    try:
        with socket.create_connection((host, port), timeout=2):
            print(f"allowed gateway reachable: {host}:{port}")
    except OSError as e:
        print(f"FAIL: gateway unreachable: {e}")
        failed.append((host, port))

if failed:
    print(f"FAIL: investigator_net isolation violated for {failed}")
    sys.exit(1)
print("OK: investigator_net isolated; alertmanager write API blocked; gateway is the only bridge")
