import json

import httpx
import pytest

from tracepilot.application.deepseek import DeepSeekClient, ModelFailure, ModelReply


async def test_only_fixed_deepseek_json_thinking_endpoint():
    def handler(request):
        assert request.url == "https://api.deepseek.com/chat/completions"
        assert request.method == "POST"
        assert request.headers["Authorization"] == "Bearer test-only"
        payload = json.loads(request.content)
        assert payload["model"] == "deepseek-flash"
        assert payload["thinking"] == {"type": "enabled"}
        assert payload["reasoning_effort"] == "high"
        assert payload["response_format"] == {"type": "json_object"}
        assert payload["max_tokens"] == 4096
        assert not {"tools", "temperature"} & payload.keys()
        return httpx.Response(
            200,
            json={
                "id": "test-response",
                "model": "deepseek-flash",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": '{"hypotheses":[]}',
                            "_".join(("reasoning", "content")): "do not retain",
                        },
                    }
                ],
                "usage": {"prompt_tokens": 43, "completion_tokens": 60},
            },
        )

    async with DeepSeekClient("test-only", httpx.MockTransport(handler)) as client:
        reply = await client.complete("JSON object", "JSON input")
    assert isinstance(reply, ModelReply) and reply.content == {"hypotheses": []}
    assert reply.input_tokens == 43 and reply.output_tokens == 60
    assert reply.request_id == "test-response"
    assert "do not retain" not in repr(reply)


@pytest.mark.parametrize(
    ("status", "finish", "content", "code", "retryable"),
    [
        (429, "stop", "{}", "MODEL_UNAVAILABLE", True),
        (503, "stop", "{}", "MODEL_UNAVAILABLE", True),
        (401, "stop", "{}", "MODEL_UNAVAILABLE", False),
        (302, "stop", "{}", "MODEL_UNAVAILABLE", False),
        (200, "length", "{}", "OUTPUT_REJECTED", True),
        (200, "stop", "  ", "OUTPUT_REJECTED", True),
        (200, "stop", "invalid", "OUTPUT_REJECTED", True),
        (200, "stop", "[]", "OUTPUT_REJECTED", True),
    ],
)
async def test_deepseek_failure_contract(status, finish, content, code, retryable):
    def handler(_):
        return httpx.Response(
            status,
            json={
                "id": "response",
                "model": "deepseek-flash",
                "choices": [
                    {"finish_reason": finish, "message": {"content": content}},
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        )

    async with DeepSeekClient("test-only", httpx.MockTransport(handler)) as client:
        with pytest.raises(ModelFailure) as error:
            await client.complete("JSON", "JSON")
    assert error.value.status == code and error.value.retryable == retryable


async def test_transport_timeout_and_nested_json_fail_closed():
    def timeout(request):
        raise httpx.ReadTimeout("private mock transport data", request=request)

    async with DeepSeekClient("test-only", httpx.MockTransport(timeout)) as client:
        with pytest.raises(ModelFailure) as deadline:
            await client.complete("JSON", "JSON")
    assert deadline.value.status == "MODEL_UNAVAILABLE" and deadline.value.retryable
    assert "private mock" not in str(deadline.value)

    def too_deep(_):
        return httpx.Response(200, content=b"[" * 2000 + b"0" + b"]" * 2000)

    async with DeepSeekClient("test-only", httpx.MockTransport(too_deep)) as client:
        with pytest.raises(ModelFailure) as nested:
            await client.complete("JSON", "JSON")
    assert nested.value.status == "OUTPUT_REJECTED"
