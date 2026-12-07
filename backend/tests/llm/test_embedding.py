"""嵌入（respx 模拟硅基流动）：查询说明、dimensions、分批与排序、维度检查、截断、记账。"""

from decimal import Decimal

import httpx
import pytest
import respx

from cicada.platform.llm.errors import BadRequestError, CapabilityError, ProviderAuthError
from cicada.platform.llm.router import EMBED_MAX_CHARS
from cicada.platform.llm.types import CallContext
from cicada.platform.llm.usage import InMemoryUsageRecorder
from tests.llm.support import SILICONFLOW, load, make_router, raw_config, request_json

EMBED_URL = f"{SILICONFLOW}/embeddings"
CTX = CallContext(purpose="records.embed", subject_type="record", subject_id="3")


def vector(seed: float, dims: int = 1024) -> list[float]:
    return [seed] * dims


def response(vectors: list[list[float]], *, indexes: list[int] | None = None) -> httpx.Response:
    indexes = indexes if indexes is not None else list(range(len(vectors)))
    return httpx.Response(
        200,
        json={
            "object": "list",
            "model": "Qwen/Qwen3-Embedding-8B",
            "data": [
                {"object": "embedding", "index": i, "embedding": v}
                for i, v in zip(indexes, vectors, strict=True)
            ],
            "usage": {"prompt_tokens": 10 * len(vectors), "total_tokens": 10 * len(vectors)},
        },
    )


async def test_query_uses_qwen_instruction_format_and_dimensions() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        route = mock.post(EMBED_URL).mock(return_value=response([vector(0.1)]))
        result = await router.embedding().embed_query("上周跑步几次", CTX)
    body = request_json(route.calls.last.request)
    assert body["input"] == [
        "Instruct: Given a question, retrieve the user's notes\nQuery:上周跑步几次"
    ]
    assert body["dimensions"] == 1024
    assert body["encoding_format"] == "float"
    assert body["model"] == "Qwen/Qwen3-Embedding-8B"
    assert route.calls.last.request.headers["authorization"] == "Bearer sk-silicon-test"
    assert len(result) == 1024
    (call,) = recorder.calls
    assert (call.kind, call.role, call.input_tokens) == ("embedding", "embedding", 10)
    assert call.cost_cny == Decimal("0.000003")  # 10 × 0.29 / 1e6，四舍五入
    assert call.peak is False
    assert router.embedding().info.embed_model_id == "siliconflow/Qwen/Qwen3-Embedding-8B@1024"
    await router.aclose()


async def test_documents_are_batched_and_ordered_by_index() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)  # batch_size = 2
    with respx.mock() as mock:
        route = mock.post(EMBED_URL).mock(
            side_effect=[
                response([vector(0.2), vector(0.1)], indexes=[1, 0]),  # 乱序返回
                response([vector(0.3), vector(0.4)]),
                response([vector(0.5)]),
            ]
        )
        result = await router.embedding().embed_documents(["一", "二", "三", "四", "五"], CTX)
    assert route.call_count == 3
    assert request_json(route.calls[0].request)["input"] == ["一", "二"]  # 文档原样发送
    assert [v[0] for v in result] == [0.1, 0.2, 0.3, 0.4, 0.5]
    assert len(recorder.calls) == 3  # 每批一条
    await router.aclose()


async def test_no_dimensions_param_when_model_does_not_declare_it() -> None:
    raw = raw_config()
    raw["providers"]["siliconflow"]["models"]["Qwen/Qwen3-Embedding-8B"]["embedding"] = {
        "allowed_dimensions": None
    }
    router = make_router(load(raw))
    with respx.mock() as mock:
        route = mock.post(EMBED_URL).mock(return_value=response([vector(0.1)]))
        await router.embedding().embed_documents(["一"], CTX)
    assert "dimensions" not in request_json(route.calls.last.request)
    await router.aclose()


async def test_dimension_mismatch_raises_and_marks_health() -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.post(EMBED_URL).mock(return_value=response([vector(0.1, 768)]))
        with pytest.raises(CapabilityError, match="768"):
            await router.embedding().embed_query("x", CTX)
    assert router.health.get("embedding").status == "dimension_mismatch"
    await router.aclose()


async def test_empty_text_is_rejected_without_request() -> None:
    router = make_router()
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(EMBED_URL)
        with pytest.raises(BadRequestError):
            await router.embedding().embed_documents(["有内容", "  "], CTX)
    assert route.call_count == 0
    await router.aclose()


async def test_long_text_is_truncated(caplog: pytest.LogCaptureFixture) -> None:
    router = make_router()
    with respx.mock() as mock:
        route = mock.post(EMBED_URL).mock(return_value=response([vector(0.1)]))
        await router.embedding().embed_documents(["字" * (EMBED_MAX_CHARS + 100)], CTX)
    assert len(request_json(route.calls.last.request)["input"][0]) == EMBED_MAX_CHARS
    assert "截断" in caplog.text
    await router.aclose()


async def test_empty_list_makes_no_request() -> None:
    router = make_router()
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(EMBED_URL)
        assert await router.embedding().embed_documents([], CTX) == []
    assert route.call_count == 0
    await router.aclose()


async def test_auth_error() -> None:
    recorder = InMemoryUsageRecorder()
    router = make_router(recorder=recorder)
    with respx.mock() as mock:
        mock.post(EMBED_URL).mock(return_value=httpx.Response(401))
        with pytest.raises(ProviderAuthError):
            await router.embedding().embed_query("x", CTX)
    assert router.health.get("embedding").status == "auth_failed"
    assert recorder.calls[0].status == "error"
    await router.aclose()
