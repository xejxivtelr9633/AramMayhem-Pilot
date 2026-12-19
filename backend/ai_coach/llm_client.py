"""Async OpenAI-compatible Chat Completions with bounded, plain-text SSE."""

from __future__ import annotations

import asyncio
import json
import ssl
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values

from backend.paths import PROFILE


def normalize_base_url(raw: str) -> str:
    """Accept either a service root or the complete Chat Completions path."""
    address = raw.strip().rstrip("/").removesuffix("/chat/completions").rstrip("/")
    message = "请填写有效的 HTTPS 地址。本机服务可用 HTTP，地址中请勿包含密钥、账号或查询参数。"
    if not address or any(ord(c) < 33 or c in "\\?#" for c in address):
        raise ValueError(message)
    try:
        parts = urlsplit(address)
        local = parts.hostname in {"127.0.0.1", "::1", "localhost"}
        if (
            not parts.hostname
            or "@" in parts.netloc
            or parts.netloc.endswith(":")
            or parts.port == 0
            or (parts.scheme != "https" and not (parts.scheme == "http" and local))
        ):
            raise ValueError
        parsed = httpx.URL(address)
        if parsed.host != parts.hostname or parsed.userinfo:
            raise ValueError
    except (ValueError, httpx.InvalidURL, UnicodeError):
        raise ValueError(message) from None
    return address


class CoachUnavailable(Exception):
    """Expected connection or protocol failure; never expose provider errors or keys."""

    def __init__(self, reason: int | str = "invalid"):
        self.reason = reason
        super().__init__()

    def message(self) -> str:
        return {
            400: "请求被拒绝，请检查模型名称和接口类型。",
            401: "密钥验证失败，请检查 API 密钥。",
            403: "服务拒绝访问，请检查模型权限。",
            404: "找不到接口或模型，请检查地址是否需要包含 /v1。",
            429: "请求受限，请检查可用额度或稍后再试。",
            "timeout": "连接或读取超时，请稍后再试。",
            "server": "模型服务暂时不可用，请稍后再试。",
            "network": "无法连接服务，请检查地址、网络和服务证书。",
        }.get(self.reason, "未收到有效回复，请检查模型是否支持流式对话。")


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    model: str
    api_key: str = field(repr=False)
    connect_timeout: float = 3.0
    read_timeout: float = 8.0

    def __post_init__(self):
        object.__setattr__(self, "base_url", normalize_base_url(self.base_url))
        if (
            not self.model.strip()
            or any(ord(c) < 32 for c in self.model)
            or not self.api_key
            or not self.api_key.isascii()
            or any(ord(c) < 33 or ord(c) > 126 for c in self.api_key)
        ):
            raise ValueError("请检查参谋连接设置")

    @classmethod
    def from_env(cls, path: Path = PROFILE / ".env") -> LLMConfig | None:
        if not path.is_file():
            return None
        try:
            env = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
            return cls(
                (env.get("OPENAI_BASE_URL") or "").strip().rstrip("/"),
                (env.get("OPENAI_MODEL") or "").strip(),
                (env.get("OPENAI_API_KEY") or "").strip(),
            )
        except (OSError, ValueError):
            return None

    def public(self) -> dict:
        parts = urlsplit(self.base_url)
        return {
            "endpoint": f"{parts.scheme}://{parts.netloc}",
            "model": self.model,
            "connect_timeout": self.connect_timeout,
            "read_timeout": self.read_timeout,
        }


class LLMClient:
    def __init__(self, config: LLMConfig):
        self.config = config
        self._tls: ssl.SSLContext | None = None

    async def _http(self, timeout: httpx.Timeout) -> httpx.AsyncClient:
        # Loading certificate roots and initializing an HTTP transport can block
        # the Windows event loop. Reuse a verified TLS context across requests.
        if self._tls is None:
            self._tls = await asyncio.to_thread(ssl.create_default_context)
        return await asyncio.to_thread(
            httpx.AsyncClient,
            timeout=timeout,
            verify=self._tls,
            trust_env=False,
            follow_redirects=False,
        )

    async def stream(self, prompt: str) -> AsyncIterator[str]:
        cfg = self.config
        timeout = httpx.Timeout(cfg.read_timeout, connect=cfg.connect_timeout)
        headers = {
            "Authorization": "Bearer " + cfg.api_key,
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
        }
        body = {
            "model": cfg.model,
            "stream": True,
            "messages": [{"role": "user", "content": prompt}],
        }
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        if len(payload) > 1200:
            raise CoachUnavailable
        try:
            async with (
                asyncio.timeout(25),
                await self._http(timeout) as http,
                http.stream(
                    "POST",
                    cfg.base_url.rstrip("/") + "/chat/completions",
                    content=payload.encode(),
                    headers=headers,
                ) as response,
            ):
                response.raise_for_status()
                received = 0
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        if not received:
                            raise CoachUnavailable
                        return
                    if not data:
                        continue
                    event = json.loads(data)
                    choices = event.get("choices")
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        received += len(piece)
                        if received > 2400:
                            raise CoachUnavailable
                        yield piece
                raise CoachUnavailable  # partial reply without [DONE]
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            raise CoachUnavailable("server" if code >= 500 else code) from None
        except (TimeoutError, httpx.TimeoutException):
            raise CoachUnavailable("timeout") from None
        except (OSError, httpx.HTTPError):
            raise CoachUnavailable("network") from None
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            raise CoachUnavailable from None

    async def test(self) -> dict:
        start = time.perf_counter()
        try:
            async with aclosing(self.stream("只回复一个字：好")) as stream:
                async for _ in stream:
                    return {"ok": True, "latency_ms": round((time.perf_counter() - start) * 1000)}
        except CoachUnavailable as exc:
            return {"ok": False, "message": exc.message()}
        return {"ok": False, "message": "没有收到模型回复。"}
