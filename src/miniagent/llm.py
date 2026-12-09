"""LLM 传输层。

只做一件事：把 messages 发到 OpenAI 兼容的 /chat/completions，拿回**原始文本**。
不使用任何 SDK 的工具调用循环，也不解析 tool_calls——解析在 parser.py 里自己做。
"""

from __future__ import annotations

import time
from typing import Protocol


class LLMError(RuntimeError):
    """LLM 调用最终失败。

    retryable=False 表示重试没有意义（401/403/400 这类），调用方应立即失败。
    """

    def __init__(self, message: str, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class LLM(Protocol):
    def complete(self, messages: list[dict]) -> str: ...


class OpenAICompatLLM:
    """OpenAI 兼容接口的最小客户端，带指数退避重试。

    仅依赖 httpx 做 HTTP 传输（延迟导入，测试时不需要安装）。
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.2,
        timeout: float = 60.0,
        retries: int = 2,
        backoff: float = 0.8,
        transport=None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self._transport = transport
        self.last_usage: dict = {}

    def _post(self, messages: list[dict]) -> str:
        import httpx  # 延迟导入：只在真正调用时才需要

        url = self.base_url + "/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        client_kwargs = {"timeout": self.timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        with httpx.Client(**client_kwargs) as client:
            resp = client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            # 429（限流）和 5xx 值得重试；其余 4xx 是请求本身有问题，重试只会拖延报错
            retryable = resp.status_code == 429 or resp.status_code >= 500
            raise LLMError(f"HTTP {resp.status_code}: {resp.text[:300]}", retryable=retryable)
        data = resp.json()
        self.last_usage = data.get("usage", {}) or {}
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as exc:
            raise LLMError(f"响应结构异常: {str(data)[:300]}") from exc

    def complete(self, messages: list[dict]) -> str:
        last_err: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                return self._post(messages)
            except LLMError as exc:
                if not exc.retryable:
                    raise  # 认证/参数错误，重试无意义，立刻失败
                last_err = exc
                if attempt < self.retries:
                    time.sleep(self.backoff * (2**attempt))
            except Exception as exc:  # 网络错误、超时、JSON 解析失败
                last_err = exc
                if attempt < self.retries:
                    time.sleep(self.backoff * (2**attempt))
        raise LLMError(f"LLM 调用失败（已重试 {self.retries} 次）: {last_err}")


class MockLLM:
    """剧本化假模型：按顺序吐出预设回复，用于离线测试。

    scripts 可以是字符串列表（按调用顺序消费），也可以是 callable(messages)。
    用完后继续调用会抛错，避免测试里静默通过。
    """

    def __init__(self, scripts) -> None:
        self._scripts = list(scripts) if not callable(scripts) else scripts
        self.calls: list[list[dict]] = []
        self._cursor = 0

    def complete(self, messages: list[dict]) -> str:
        self.calls.append([dict(m) for m in messages])
        if callable(self._scripts):
            return self._scripts(messages)
        if self._cursor >= len(self._scripts):
            raise LLMError(
                f"MockLLM 剧本已耗尽：第 {self._cursor + 1} 次调用没有预设回复"
            )
        out = self._scripts[self._cursor]
        self._cursor += 1
        return out
