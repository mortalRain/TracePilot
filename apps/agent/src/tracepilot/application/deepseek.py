import asyncio
import json
import re
from dataclasses import dataclass
from time import monotonic
from typing import Literal

import httpx

MODEL_ID = "deepseek-flash"
MODEL_VERSION = "DeepSeek-V4.1-Flash-1017"
PROMPT_VERSION = "wp01b6-v1"
ENDPOINT = "https://api.deepseek.com/chat/completions"
TIMEOUT = 60
MAX_OUTPUT_TOKENS = 4096
MAX_INPUT = 64 * 1024
MAX_RESPONSE = 256 * 1024
FailureStatus = Literal["MODEL_UNAVAILABLE", "OUTPUT_REJECTED"]


@dataclass(frozen=True)
class ModelUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    request_id: str | None = None


@dataclass(frozen=True)
class ModelReply(ModelUsage):
    content: dict[str, object] | None = None


class ModelFailure(Exception):
    def __init__(
        self,
        status: FailureStatus,
        *,
        retryable: bool,
        usage: ModelUsage = ModelUsage(),
        reason: str = "REQUEST_FAILED",
    ):
        super().__init__(status)
        self.status = status
        self.retryable = retryable
        self.usage = usage
        self.reason = reason


class DeepSeekClient:
    def __init__(self, api_key: str, transport: httpx.AsyncBaseTransport | None = None):
        self.configured = bool(api_key)
        self.client = httpx.AsyncClient(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            verify=True,
            timeout=TIMEOUT,
            headers={"Authorization": f"Bearer {api_key}", "Accept-Encoding": "identity"},
        )

    async def __aenter__(self) -> "DeepSeekClient":
        await self.client.__aenter__()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.client.aclose()

    async def complete(self, system: str, user: str) -> ModelReply:
        if not self.configured:
            raise ModelFailure("MODEL_UNAVAILABLE", retryable=False, reason="CREDENTIAL_MISSING")
        if len(system.encode()) + len(user.encode()) > MAX_INPUT:
            raise ModelFailure("OUTPUT_REJECTED", retryable=False, reason="INPUT_BUDGET")
        payload = {
            "model": MODEL_ID,
            "response_format": {"type": "json_object"},
            "thinking": {"type": "enabled"},
            "reasoning_effort": "high",
            "max_tokens": MAX_OUTPUT_TOKENS,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        started = monotonic()
        request_id: str | None = None
        try:
            async with (
                asyncio.timeout(TIMEOUT),
                self.client.stream("POST", ENDPOINT, json=payload) as response,
            ):
                status = response.status_code
                request_id = safe_request_id(response.headers.get("x-request-id"))
                if status != 200:
                    reason = "CREDENTIAL_REJECTED" if status == 401 else f"HTTP_{status}"
                    raise ModelFailure(
                        "MODEL_UNAVAILABLE",
                        retryable=status == 429 or 500 <= status < 600,
                        usage=ModelUsage(latency_ms=elapsed(started), request_id=request_id),
                        reason=reason,
                    )
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValueError("Unexpected content encoding")
                data = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=8192):
                    if len(data) + len(chunk) > MAX_RESPONSE:
                        raise ValueError("Response size limit")
                    data.extend(chunk)
        except (httpx.HTTPError, TimeoutError):
            raise ModelFailure(
                "MODEL_UNAVAILABLE",
                retryable=True,
                usage=ModelUsage(latency_ms=elapsed(started), request_id=request_id),
                reason="MODEL_TRANSPORT",
            ) from None
        except ValueError:
            raise ModelFailure(
                "OUTPUT_REJECTED",
                retryable=True,
                usage=ModelUsage(latency_ms=elapsed(started), request_id=request_id),
                reason="INVALID_RESPONSE",
            ) from None

        usage = ModelUsage(latency_ms=elapsed(started), request_id=request_id)
        try:
            document = json.loads(data)
            usage = ModelUsage(
                input_tokens=token_count(document["usage"]["prompt_tokens"]),
                output_tokens=token_count(
                    document["usage"]["completion_tokens"], MAX_OUTPUT_TOKENS
                ),
                latency_ms=usage.latency_ms,
                request_id=request_id or safe_request_id(document.get("id")),
            )
            if document["model"] not in {MODEL_ID, MODEL_VERSION}:
                raise ValueError("Unexpected model ID")
            [choice] = document["choices"]
            if choice["finish_reason"] != "stop":
                raise ValueError("Incomplete model response")
            content = choice["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Missing model JSON")
            result = json.loads(content)
            if not isinstance(result, dict):
                raise ValueError("Expected JSON object")
            return ModelReply(
                usage.input_tokens, usage.output_tokens, usage.latency_ms, usage.request_id, result
            )
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise ModelFailure(
                "OUTPUT_REJECTED", retryable=True, usage=usage, reason="INVALID_RESPONSE"
            ) from None


def safe_request_id(value: object) -> str | None:
    if (
        isinstance(value, str)
        and not value.startswith("sk-")
        and re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", value)
    ):
        return value
    return None


def token_count(value: object, maximum: int = 1_000_000) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("Invalid token usage")
    return value


def elapsed(start: float) -> int:
    return round((monotonic() - start) * 1000)
