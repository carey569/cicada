"""400 响应里「输入超过上下文长度」识别成 ContextTooLongError，其它 400 仍是 BadRequestError。"""

import httpx
import openai
import pytest

from cicada.platform.llm.errors import BadRequestError, ContextTooLongError
from cicada.platform.llm.openai_completions.errors import map_openai_error


def _bad_request(body: object, message: str) -> openai.BadRequestError:
    request = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
    response = httpx.Response(400, request=request, json=body)
    return openai.BadRequestError(message, response=response, body=body)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {"error": {"code": "context_length_exceeded", "message": "too long"}},
            "Error code: 400",
        ),
        (
            {"error": {"message": "This model's maximum context length is 1048576 tokens."}},
            "This model's maximum context length is 1048576 tokens.",
        ),
        ({"error": {"message": "输入超过上下文长度"}}, "输入超过上下文长度"),
    ],
)
def test_context_length_400_maps_to_context_too_long(body: object, message: str) -> None:
    mapped = map_openai_error(_bad_request(body, message), provider="deepseek", model="m")
    assert isinstance(mapped, ContextTooLongError)
    assert isinstance(mapped, BadRequestError)  # 仍然是 400 一类


def test_other_400_stays_bad_request() -> None:
    err = _bad_request({"error": {"message": "invalid tool_calls"}}, "invalid tool_calls")
    mapped = map_openai_error(err, provider="deepseek", model="m")
    assert type(mapped) is BadRequestError
