from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Iterator


class LLMError(RuntimeError):
    """The configured OpenAI-compatible chat endpoint could not answer."""


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def _error_text(error: Any) -> str:
    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or error)[:400]
    return str(error)[:400]


def llm_settings(cfg: dict[str, Any]) -> dict[str, Any]:
    """Read the public LLM configuration and resolve its API key from the env.

    The key itself is never stored in config.json and is never returned by the
    UI API; only the environment-variable name is configurable.
    """

    base_url = str(cfg.get("llm_base_url") or "").strip().rstrip("/")
    model = str(cfg.get("llm_model") or "").strip()
    key_env = str(cfg.get("llm_api_key_env") or "").strip()
    key = os.environ.get(key_env, "") if key_env else ""
    auth_mode = str(cfg.get("llm_auth_mode") or "bearer").strip().lower()
    if auth_mode not in {"bearer", "dsh-account"}:
        auth_mode = "bearer"
    return {
        "base_url": base_url,
        "model": model,
        "api_key_env": key_env,
        "api_key_configured": bool(key),
        "configured": bool(base_url and model),
        "auth_mode": auth_mode,
    }


def _chat_url(base_url: str) -> str:
    base = base_url.strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


class OpenAICompatibleClient:
    """Small stdlib client for chat completions.

    Works with local OpenAI-compatible servers (Ollama, LM Studio, vLLM) and
    hosted providers that expose the same /chat/completions protocol. Streaming
    is parsed from the usual ``data: {...}`` SSE frames.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str = "",
        timeout: float = 120.0,
        max_tokens: int = 1200,
        temperature: float = 0.1,
        auth_mode: str = "bearer",
    ) -> None:
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.auth_mode = "dsh-account" if auth_mode == "dsh-account" else "bearer"
        self.url = _chat_url(base_url)

    def _scrub(self, text: str) -> str:
        if self.api_key and self.api_key in text:
            return text.replace(self.api_key, "***")
        return text

    def _payload(self, messages: list[dict[str, Any]], *, stream: bool, max_tokens: int | None) -> bytes:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            "temperature": self.temperature,
            "max_tokens": int(max_tokens if max_tokens is not None else self.max_tokens),
        }
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def _open(
        self,
        messages: list[dict[str, Any]],
        *,
        stream: bool,
        max_tokens: int | None = None,
    ):
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        }
        if self.api_key:
            if self.auth_mode == "dsh-account":
                headers["x-dsh-auth-token"] = self.api_key
            else:
                headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(
            self.url,
            data=self._payload(messages, stream=stream, max_tokens=max_tokens),
            headers=headers,
            method="POST",
        )
        try:
            return urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read().decode("utf-8", errors="replace")
            except Exception:
                raw = ""
            message = raw[:400]
            try:
                data = json.loads(raw)
                error = data.get("error") if isinstance(data, dict) else None
                if error is not None:
                    message = _error_text(error)
                elif isinstance(data, dict) and data.get("message"):
                    message = str(data["message"])
            except Exception:
                pass
            raise LLMError(self._scrub(f"模型接口返回 HTTP {exc.code}：{message}".rstrip("："))) from exc
        except Exception as exc:
            raise LLMError(self._scrub(f"连不上模型接口：{type(exc).__name__}: {exc}")) from exc

    def complete(self, messages: list[dict[str, Any]], *, max_tokens: int | None = None) -> str:
        with self._open(messages, stream=False, max_tokens=max_tokens) as response:
            raw = response.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except Exception as exc:
            raise LLMError("模型返回了无法解析的响应") from exc
        if isinstance(data, dict) and data.get("error") is not None:
            raise LLMError(self._scrub(_error_text(data["error"])))
        choices = data.get("choices") or []
        message = (choices[0].get("message") or {}) if choices else {}
        content = _content_text(message.get("content"))
        if not content:
            raise LLMError("模型没有返回内容")
        return content

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int | None = None,
    ) -> Iterator[str]:
        response = self._open(messages, stream=True, max_tokens=max_tokens)
        emitted = False
        with response:
            content_type = str(response.headers.get("Content-Type") or "").lower()
            if "application/json" in content_type:
                raw = response.read().decode("utf-8", errors="replace")
                try:
                    data = json.loads(raw)
                except Exception as exc:
                    raise LLMError("模型返回了无法解析的响应") from exc
                if isinstance(data, dict) and data.get("error") is not None:
                    raise LLMError(self._scrub(_error_text(data["error"])))
                choices = data.get("choices") or []
                message = (choices[0].get("message") or {}) if choices else {}
                content = _content_text(message.get("content"))
                if content:
                    emitted = True
                    yield content
                if not emitted:
                    raise LLMError("模型没有返回内容")
                return
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    data = json.loads(payload)
                except Exception:
                    continue
                if isinstance(data, dict) and data.get("error") is not None:
                    raise LLMError(self._scrub(_error_text(data["error"])))
                for choice in data.get("choices") or []:
                    delta = choice.get("delta") or choice.get("message") or {}
                    content = _content_text(delta.get("content"))
                    if content:
                        emitted = True
                        yield content
        if not emitted:
            raise LLMError("模型没有返回内容")


def make_client(
    cfg: dict[str, Any],
    *,
    timeout: float = 120.0,
    max_tokens: int = 1200,
    temperature: float = 0.1,
) -> OpenAICompatibleClient | None:
    settings = llm_settings(cfg)
    if not settings["configured"]:
        return None
    return OpenAICompatibleClient(
        settings["base_url"],
        settings["model"],
        api_key=str(os.environ.get(settings["api_key_env"], "")) if settings["api_key_env"] else "",
        timeout=timeout,
        max_tokens=max_tokens,
        temperature=temperature,
        auth_mode=settings["auth_mode"],
    )
