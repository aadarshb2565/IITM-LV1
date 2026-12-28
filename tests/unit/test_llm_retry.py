import httpx
import pytest
from investigator.llm.provider import GatewayLLMProvider, _gateway_failure


def _resp(status: int, payload: dict | None = None, text: str = "") -> httpx.Response:
    request = httpx.Request("POST", "http://gateway:8090/llm/complete")
    if payload is not None:
        return httpx.Response(status, json=payload, request=request)
    return httpx.Response(status, text=text, request=request)


async def _complete(monkeypatch, outcomes):
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append(url)
        item = outcomes[len(calls) - 1]
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    provider = GatewayLLMProvider("gemini", "gemini-3.5-flash-lite", gateway_url="http://gateway:8090", gateway_token="tok")
    return calls, provider


@pytest.mark.asyncio
async def test_retries_once_on_502_and_logs_redacted_upstream_reason(monkeypatch, caplog):
    err = _resp(502, {"detail": {"upstream_status": 502, "reason": "api_key=sk-secret123 failed for user@example.com"}})
    ok = _resp(200, {"text": '{"hypotheses": []}', "model": "gemini-3.5-flash-lite", "provider": "gemini"})
    calls, provider = await _complete(monkeypatch, [err, ok])

    with caplog.at_level("WARNING", logger="investigator.llm"):
        res = await provider.complete(system="sys", user="usr", max_tokens=100, temperature=0)

    assert len(calls) == 2
    assert res.text == '{"hypotheses": []}'
    assert "upstream_status=502" in caplog.text
    assert "sk-secret123" not in caplog.text
    assert "user@example.com" not in caplog.text


@pytest.mark.asyncio
async def test_retries_once_on_timeout_then_succeeds(monkeypatch, caplog):
    ok = _resp(200, {"text": "{}", "model": "m", "provider": "gemini"})
    calls, provider = await _complete(monkeypatch, [httpx.ReadTimeout("timed out"), ok])

    with caplog.at_level("WARNING", logger="investigator.llm"):
        res = await provider.complete(system="sys", user="usr", max_tokens=100, temperature=0)

    assert len(calls) == 2
    assert res.text == "{}"
    assert "upstream_status=timeout" in caplog.text


@pytest.mark.asyncio
async def test_no_more_than_two_attempts_on_persistent_503(monkeypatch, caplog):
    err = _resp(503, {"detail": {"upstream_status": 503, "reason": "service unavailable"}})
    calls, provider = await _complete(monkeypatch, [err, err])

    with caplog.at_level("WARNING", logger="investigator.llm"):
        with pytest.raises(RuntimeError, match="upstream_status=503"):
            await provider.complete(system="sys", user="usr", max_tokens=100, temperature=0)

    assert len(calls) == 2
    assert caplog.text.count("upstream_status=503") == 2


def test_gateway_failure_redacts_reason():
    r = _resp(502, {"detail": {"upstream_status": 429, "reason": "token=abc123 xyz@example.com"}})
    status, reason = _gateway_failure(r)
    assert status == 429
    assert "abc123" not in reason
    assert "xyz@example.com" not in reason
