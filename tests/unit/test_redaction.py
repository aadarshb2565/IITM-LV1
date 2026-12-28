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


def test_redact_obj_masks_credential_and_authorization_keys():
    obj = {
        "credential": "super-secret",
        "authorization": "Bearer token123",
        "api_key": "sk-ant-xyz",
        "safe_field": "keep-me",
    }
    out = redact_obj(obj)
    assert out["credential"] == "[REDACTED]"
    assert out["authorization"] == "[REDACTED]"
    assert out["api_key"] == "[REDACTED]"
    assert out["safe_field"] == "keep-me"


def test_redact_text_obvious_credential_string():
    text = "password=hunter2 and token=abcdef"
    out = redact_text(text)
    assert "hunter2" not in out
    assert "abcdef" not in out


def test_redact_text_preserves_diagnosis_evidence():
    text = "Component dbt_runner failed with exit code 1 at 2026-12-28T19:00Z"
    out = redact_text(text)
    assert "dbt_runner" in out
    assert "exit code 1" in out

