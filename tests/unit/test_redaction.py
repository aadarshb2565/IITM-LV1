from investigator.redaction import redact_obj, redact_text


def test_redact_secret_and_email():
    text = "api_key=sk-ant-abc123 user@example.com"
    out = redact_text(text)
    assert "sk-ant" not in out
    assert "user@example.com" not in out
    assert "[REDACTED]" in out or "REDACTED" in out


def test_redact_obj_password():
    obj = {"password": "secret", "nested": {"token": "abc", "ok": "value"}}
    out = redact_obj(obj)
    assert out["password"] == "[REDACTED]"
    assert out["nested"]["token"] == "[REDACTED]"
    assert out["nested"]["ok"] == "value"
