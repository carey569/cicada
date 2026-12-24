"""对话接口：``/api/v1/conversations``（详细设计 §7、§9）。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | ``/conversations`` | 新建会话（请求体可以为空），绑定当前 ``agent`` 模型 |
| GET | ``/conversations`` | 会话列表，按 ``lastTurnAt`` 倒序（还没有轮次的排最后） |
| GET | ``/conversations/{conversation_id}`` | 会话详情，含最近 30 轮（按时间从旧到新） |
| GET | ``/conversations/{conversation_id}/turns`` | 更早的轮次：第 1 页是最新的 ``pageSize`` 轮，页内按时间从旧到新 |
| POST | ``/conversations/{conversation_id}/messages`` | 发消息，返回 SSE 流 |
| POST | ``/conversations/{conversation_id}/turns/{turn_id}/cancel`` | 停止生成 |

离开页面只会断开 SSE 连接，服务端会把这一轮答完（回到对话页时从会话详情看到完整回答）；
要中止生成，前端调用「停止」接口。
"""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Query, status
from fastapi.responses import JSONResponse, StreamingResponse

from cicada.assistant.app.cancel_turn import CancelTurn
from cicada.assistant.app.conversations import (
    CreateConversation,
    GetConversation,
    ListConversations,
    ListTurns,
)
from cicada.assistant.app.resolve_approval import ResolveApproval
from cicada.assistant.app.start_turn import StartTurn, StartTurnCommand
from cicada.assistant.app.supervisor import TurnSupervisor
from cicada.assistant.app.trace import ConversationTrace, GetConversationTrace
from cicada.platform.api import (
    ApiResponse,
    Page,
    PageParams,
    idempotency_key_header,
    ok,
    page_params,
    sse_response,
)

from .schemas import (
    CancelTurnOut,
    ConversationDetailOut,
    ConversationItemOut,
    ConversationOut,
    ResolveApprovalIn,
    ResolveApprovalOut,
    SendMessageIn,
    TurnOut,
    cancel_out,
    conversation_item_out,
    conversation_out,
    detail_out,
    resolve_out,
    turn_page_out,
)
from .sse import stream_turn

_MAX_ID = 2**63 - 1
type ConversationIdPath = Annotated[int, Path(ge=1, le=_MAX_ID, description="会话 ID")]
type TurnIdPath = Annotated[int, Path(ge=1, le=_MAX_ID, description="轮次 ID")]

SSE_DOC = (
    "返回 `text/event-stream`，事件依次为 `turn` → `thinking` / `text` / `tool_start` / `tool_end` / "
    "`approval` / `approval_end` / `citation` / `reminder` → `done` 或 `error`（最后一条）。"
    "`approval` 表示有工具调用在等用户确认（用 `POST .../approvals/{callId}` 回应）。开始推流前发现的问题按统一响应体返回："
    "404 `CONVERSATION_NOT_FOUND`、400 `INVALID_ARGUMENT`、503 `MODEL_UNAVAILABLE`、"
    "409 `TURN_IN_PROGRESS`、409 `CONFLICT`（同一个 Idempotency-Key 已发起过，data 带 turnId）。"
)


def _trace_out(trace: ConversationTrace) -> dict[str, object]:
    return {
        "conversationId": str(trace.conversation_id),
        "model": trace.model,
        "turns": [
            {
                "turnId": str(t.turn_id),
                "status": t.status,
                "userText": t.user_text,
                "startedAt": t.started_at.isoformat().replace("+00:00", "Z"),
                "finishedAt": (
                    t.finished_at.isoformat().replace("+00:00", "Z")
                    if t.finished_at is not None
                    else None
                ),
                "durationMs": t.duration_ms,
                "steps": [
                    {
                        "step": s.step,
                        "model": s.model,
                        "inputTokens": s.input_tokens,
                        "cacheHitTokens": s.cache_hit_tokens,
                        "outputTokens": s.output_tokens,
                        "reasoningTokens": s.reasoning_tokens,
                        "tools": [
                            {
                                "name": tool.name,
                                "label": tool.label,
                                "ok": tool.ok,
                                "durationMs": tool.duration_ms,
                            }
                            for tool in s.tools
                        ],
                    }
                    for s in t.steps
                ],
            }
            for t in trace.turns
        ],
    }


def build_router(
    *,
    create: CreateConversation,
    list_conversations: ListConversations,
    get_conversation: GetConversation,
    list_turns: ListTurns,
    get_trace: GetConversationTrace | None = None,
    start_turn: StartTurn,
    supervisor: TurnSupervisor,
    cancel_turn: CancelTurn,
    resolve_approval: ResolveApproval,
    ping_interval_s: float = 15.0,
) -> APIRouter:
    """创建路由（用例由 ``module.build`` 注入）。"""
    router = APIRouter(prefix="/conversations", tags=["conversations"])

    @router.post(
        "",
        summary="新建会话",
        status_code=status.HTTP_201_CREATED,
        response_model=ApiResponse[ConversationOut],
    )
    async def create_conversation() -> JSONResponse:
        conversation = await create()
        return ok(conversation_out(conversation), status_code=status.HTTP_201_CREATED)

    @router.get(
        "",
        summary="会话列表（按最后一轮的时间倒序）",
        response_model=ApiResponse[Page[ConversationItemOut]],
    )
    async def list_all(params: Annotated[PageParams, Depends(page_params)]) -> JSONResponse:
        page = await list_conversations(params.page, params.page_size)
        return ok(
            Page[ConversationItemOut](
                items=[conversation_item_out(s) for s in page.items],
                total=page.total,
                page=page.page,
                page_size=page.page_size,
            )
        )

    @router.get(
        "/{conversation_id}",
        summary="会话详情（含最近 30 轮）",
        response_model=ApiResponse[ConversationDetailOut],
    )
    async def get_one(conversation_id: ConversationIdPath) -> JSONResponse:
        return ok(detail_out(await get_conversation(conversation_id)))

    @router.get(
        "/{conversation_id}/turns",
        summary="历史轮次分页（第 1 页最新，页内按时间从旧到新）",
        response_model=ApiResponse[Page[TurnOut]],
    )
    async def turns(
        conversation_id: ConversationIdPath,
        page: Annotated[int, Query(ge=1, description="页码，从 1 开始；第 1 页是最新的")] = 1,
        page_size: Annotated[
            int, Query(alias="pageSize", ge=1, le=100, description="每页轮数，默认 30")
        ] = 30,
    ) -> JSONResponse:
        return ok(turn_page_out(await list_turns(conversation_id, page, page_size)))

    @router.get(
        "/{conversation_id}/trace",
        summary="会话执行轨迹（每步 token 用量、工具调用耗时）",
    )
    async def trace(conversation_id: ConversationIdPath) -> JSONResponse:
        if get_trace is None:
            return ok({"conversationId": str(conversation_id), "model": "", "turns": []})
        return ok(_trace_out(await get_trace(conversation_id)))

    @router.post(
        "/{conversation_id}/messages",
        summary="发一条消息（SSE 流）",
        description=SSE_DOC,
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}, "description": "对话事件流"}},
    )
    async def send_message(
        conversation_id: ConversationIdPath,
        body: Annotated[SendMessageIn, Body()],
        idempotency_key: Annotated[str | None, Depends(idempotency_key_header)],
    ) -> StreamingResponse:
        started = await start_turn(
            StartTurnCommand(
                conversation_id=conversation_id, text=body.text, idempotency_key=idempotency_key
            )
        )
        subscription = supervisor.launch(started)
        return sse_response(stream_turn(started, subscription, ping_interval=ping_interval_s))

    @router.post(
        "/{conversation_id}/turns/{turn_id}/cancel",
        summary="停止生成（该轮整轮不进入后续上下文）",
        response_model=ApiResponse[CancelTurnOut],
    )
    async def cancel(conversation_id: ConversationIdPath, turn_id: TurnIdPath) -> JSONResponse:
        return ok(cancel_out(await cancel_turn(conversation_id, turn_id)))

    @router.post(
        "/{conversation_id}/turns/{turn_id}/approvals/{call_id}",
        summary="回应一条确认（允许 / 不允许执行这次工具调用）",
        description="409 `APPROVAL_NOT_PENDING`：已经处理过、已经超时，或者那一轮已经结束。",
        response_model=ApiResponse[ResolveApprovalOut],
    )
    async def resolve(
        conversation_id: ConversationIdPath,
        turn_id: TurnIdPath,
        call_id: Annotated[str, Path(min_length=1, max_length=200, description="工具调用 ID")],
        body: Annotated[ResolveApprovalIn, Body()],
    ) -> JSONResponse:
        outcome = resolve_approval(conversation_id, turn_id, call_id, body.allow)
        return ok(resolve_out(call_id, outcome))

    return router
