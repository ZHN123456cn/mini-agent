"""LLM 传输层测试：重试策略与响应解析，用 httpx.MockTransport，不联网。"""

import pytest

httpx = pytest.importorskip("httpx")

from miniagent.llm import LLMError, OpenAICompatLLM


def _make(status: int, retries: int = 2, body: dict | None = None):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        payload = body if body is not None else {"error": {"message": "boom"}}
        return httpx.Response(status, json=payload)

    llm = OpenAICompatLLM(
        "https://example.invalid/v1",
        "key",
        "model",
        retries=retries,
        backoff=0.0,
        transport=httpx.MockTransport(handler),
    )
    return llm, calls


def test_auth_error_is_not_retried():
    """401 重试没有意义，只应请求一次就失败。"""
    llm, calls = _make(401)
    with pytest.raises(LLMError) as exc:
        llm.complete([{"role": "user", "content": "hi"}])
    assert calls["n"] == 1
    assert exc.value.retryable is False
    assert "401" in str(exc.value)


def test_bad_request_is_not_retried():
    llm, calls = _make(400)
    with pytest.raises(LLMError):
        llm.complete([{"role": "user", "content": "hi"}])
    assert calls["n"] == 1


def test_server_error_is_retried():
    llm, calls = _make(503, retries=2)
    with pytest.raises(LLMError):
        llm.complete([{"role": "user", "content": "hi"}])
    assert calls["n"] == 3  # 首次 + 2 次重试


def test_rate_limit_is_retried():
    llm, calls = _make(429, retries=1)
    with pytest.raises(LLMError):
        llm.complete([{"role": "user", "content": "hi"}])
    assert calls["n"] == 2


def test_success_returns_raw_content():
    body = {"choices": [{"message": {"content": "Thought: 好\nFinal Answer: 收到"}}], "usage": {"total_tokens": 12}}
    llm, calls = _make(200, body=body)
    out = llm.complete([{"role": "user", "content": "hi"}])
    assert out.startswith("Thought:")
    assert calls["n"] == 1
    assert llm.last_usage == {"total_tokens": 12}


def test_malformed_response_raises():
    llm, _ = _make(200, body={"choices": []})
    with pytest.raises(LLMError):
        llm.complete([{"role": "user", "content": "hi"}])
