"""Auth middleware and webhook hardening tests."""

import os
from unittest.mock import AsyncMock

# Point startup validation at the complete product config (the demo tools
# container's CONFIG_DIR points at demo/config, which only holds the two
# demo-specific override files).
os.environ["CONFIG_DIR"] = "/workspace/config"

import investigator.api.main as api_mod
from fastapi.testclient import TestClient
from investigator.api.main import app


def _client_with_auth(api_token: str, webhook_token: str) -> TestClient:
    api_mod.settings.api_auth_token = api_token
    api_mod.settings.webhook_token = webhook_token
    return TestClient(app)


def test_health_stays_open_without_token():
    c = TestClient(app)
    r = c.get("/health")
    assert r.status_code == 200


def test_api_401_without_token_when_configured():
    c = _client_with_auth("secret-token", "wh-secret")
    r = c.get("/incidents")
    assert r.status_code == 401
    assert r.json()["detail"] == "unauthorized"


def test_api_200_with_valid_token(monkeypatch):
    monkeypatch.setattr(api_mod.engine.store, "list_incidents", AsyncMock(return_value=[]))
    c = _client_with_auth("secret-token", "wh-secret")
    r = c.get("/incidents", headers={"Authorization": "Bearer secret-token"})
    assert r.status_code == 200


def test_webhook_401_without_token():
    c = _client_with_auth("api-token", "wh-secret")
    r = c.post("/webhook/alertmanager", json={"alerts": []})
    assert r.status_code == 401
    assert r.json()["detail"] == "unauthorized"


def test_webhook_401_with_wrong_token():
    c = _client_with_auth("api-token", "wh-secret")
    r = c.post(
        "/webhook/alertmanager",
        json={"alerts": []},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r.status_code == 401


def test_webhook_200_with_valid_token_accepts_alertmanager_schema(monkeypatch):
    monkeypatch.setattr(api_mod.engine, "handle_alertmanager", AsyncMock(return_value={"accepted": True}))
    c = _client_with_auth("api-token", "wh-secret")
    r = c.post(
        "/webhook/alertmanager",
        json={"alerts": [{"labels": {"alertname": "TestAlert"}, "status": "firing"}]},
        headers={"Authorization": "Bearer wh-secret"},
    )
    assert r.status_code == 200


def test_webhook_200_with_valid_token_accepts_generic_schema(monkeypatch):
    monkeypatch.setattr(api_mod.engine, "handle_alertmanager", AsyncMock(return_value={"accepted": True}))
    c = _client_with_auth("api-token", "wh-secret")
    r = c.post(
        "/webhook/alertmanager",
        json={"alertname": "GenericAlert", "status": "firing"},
        headers={"Authorization": "Bearer wh-secret"},
    )
    assert r.status_code == 200


def test_webhook_400_malformed_payload():
    c = _client_with_auth("api-token", "wh-secret")
    r = c.post(
        "/webhook/alertmanager",
        content=b"{not json",
        headers={"Authorization": "Bearer wh-secret", "Content-Type": "application/json"},
    )
    assert r.status_code == 400


def test_webhook_400_missing_alerts_and_alertname():
    c = _client_with_auth("api-token", "wh-secret")
    r = c.post(
        "/webhook/alertmanager",
        json={"foo": "bar"},
        headers={"Authorization": "Bearer wh-secret"},
    )
    assert r.status_code == 400


def test_webhook_413_payload_too_large(monkeypatch):
    monkeypatch.setattr(api_mod.engine, "handle_alertmanager", AsyncMock(return_value={"accepted": True}))
    c = _client_with_auth("api-token", "wh-secret")
    big = b"x" * (2 * 1024 * 1024)
    r = c.post(
        "/webhook/alertmanager",
        content=big,
        headers={"Authorization": "Bearer wh-secret", "Content-Type": "application/json"},
    )
    assert r.status_code == 413
