import os

from fastapi.testclient import TestClient

from warehouse_reader.main import app


def test_rejects_unknown_template():
    c = TestClient(app)
    r = c.post("/query", json={"template": "delete_everything", "params": {}})
    assert r.status_code == 400


def test_rejects_bad_identifier(monkeypatch):
    monkeypatch.setenv("WAREHOUSE_DSN", "postgresql://x:x@localhost:1/db")
    import warehouse_reader.main as m
    m.DSN = "postgresql://x:x@localhost:1/db"
    c = TestClient(m.app)
    r = c.post("/query", json={"template": "row_count", "params": {"schema": "raw;drop", "table": "orders"}})
    assert r.status_code == 400
    body = r.json()
    assert "invalid schema" in body.get("detail", "")
