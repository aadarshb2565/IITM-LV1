"""Runtime proof that investigator_net reaches only the gateway, not platform/internet."""
from __future__ import annotations

import socket
import sys

BLOCKED = [("prometheus", 9090), ("postgres", 5432), ("source-api", 8101), ("1.1.1.1", 443), ("8.8.8.8", 53)]
ALLOWED = [("gateway", 8090)]

failed = []
for host, port in BLOCKED:
    try:
        with socket.create_connection((host, port), timeout=2):
            print(f"UNEXPECTED REACHABLE: {host}:{port}")
            failed.append((host, port))
    except OSError:
        print(f"blocked: {host}:{port}")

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
print("OK: investigator_net isolated; gateway is the only bridge")
