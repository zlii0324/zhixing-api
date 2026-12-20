"""Internal Chat Completions transport. Only the backend sees the endpoint and token."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import json
import os
from urllib.parse import urlsplit

import httpx

from app.internal_url import internal_base_url


@dataclass(frozen=True)
class ModelConfig:
    url: str
    model: str
    key: str = field(repr=False)

    @classmethod
    def load(cls):
        base = internal_base_url(os.getenv("LLM__BASE_URL", "").strip())
        if not urlsplit(base).path:
            base += "/v1"
        if not base.endswith("/chat/completions"):
            base += "/chat/completions"
        model = os.getenv("LLM__MODEL", "").strip()
        key = os.getenv("LLM__API_KEY", "").strip()
        if not model or not model.isprintable() or not key or any(not 33 <= ord(c) <= 126 for c in key):
            raise ValueError("内网模型配置不完整")
        return cls(base, model, key)


def configured():
    try:
        ModelConfig.load()
        return True
    except ValueError:
        return False


def _client():
    return httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(30, connect=5))


@asynccontextmanager
async def _request(system, data, *, stream):
    config = ModelConfig.load()
    body = {
        "model": config.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, allow_nan=False)},
        ],
        "stream": stream,
    }
    if not stream:
        body["response_format"] = {"type": "json_object"}
    try:
        async with asyncio.timeout(45), _client() as client:
            async with client.stream("POST", config.url, json=body, headers={
                "Authorization": "Bearer " + config.key,
                "Accept": "text/event-stream" if stream else "application/json",
            }) as response:
                if response.status_code != 200:
                    raise ValueError("内网模型请求未成功")
                yield response
    except httpx.TimeoutException:
        raise TimeoutError("内网模型响应超时") from None
    except (httpx.HTTPError, UnicodeError, json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError):
        raise ValueError("内网模型响应异常") from None


async def generate_json(system: str, data: dict) -> dict:
    async with _request(system, data, stream=False) as response:
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > 1024 * 1024:
                raise ValueError("内网模型响应过大")
            body.extend(chunk)
        choice = json.loads(body)["choices"][0]
        if choice.get("finish_reason") not in (None, "stop"):
            raise ValueError("内网模型结果不完整")
        result = json.loads(choice["message"]["content"])
        if not isinstance(result, dict):
            raise ValueError("内网模型未返回 JSON 对象")
        return result


async def stream_text(system: str, data: dict):
    # Deliberately ignore model reasoning, usage, tool calls and upstream trace IDs.
    async with _request(system, data, stream=True) as response:
        if "text/event-stream" not in response.headers.get("content-type", "").lower():
            raise ValueError("内网模型未返回事件流")
        total = 0
        async for line in response.aiter_lines():
            total += len(line)
            if total > 1024 * 1024:
                raise ValueError("内网模型响应过大")
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if raw == "[DONE]":
                return
            packet = json.loads(raw)
            choices = packet["choices"]
            if not choices:
                continue
            choice = choices[0]
            if choice.get("finish_reason") not in (None, "stop"):
                raise ValueError("内网模型回答不完整")
            chunk = choice["delta"].get("content")
            if chunk is not None and not isinstance(chunk, str):
                raise ValueError("内网模型回答格式异常")
            if chunk:
                yield chunk
        raise ValueError("内网模型连接中断")
