from fastapi.testclient import TestClient

from gateway.main import app


def test_gateway_rejects_bad_token():
    c = TestClient(app)
    r = c.get("/prometheus/alerts")
    assert r.status_code == 401


def test_gateway_rejects_disallowed_query_chars(monkeypatch):
    monkeypatch.setenv("GATEWAY_TOKEN", "t")
    # reload module globals
    import gateway.main as m
    m.TOKEN = "t"
    c = TestClient(m.app)
    r = c.get("/prometheus/query", params={"query": "up; DROP TABLE x"}, headers={"Authorization": "Bearer t"})
    assert r.status_code == 400


def test_warehouse_template_allowlist(monkeypatch):
    import gateway.main as m
    m.TOKEN = "t"
    c = TestClient(m.app)
    r = c.post("/warehouse/query", json={"template": "drop_table", "params": {}}, headers={"Authorization": "Bearer t"})
    assert r.status_code == 400
