"""对话接口（真实数据库 + fake 模型 + 真实 reminders + 假 records）：统一响应体、错误码、SSE 事件序列、
引用、提醒事件、单轮互斥、幂等、停止、模型不可用。"""

import asyncio
import json
import math
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from cicada.platform.db import Database
from cicada.platform.llm.errors import ContextTooLongError, ProviderUnavailableError
from cicada.platform.llm.fake import FAKE_ANSWER_PREFIX, FakeReply, make_tool_call
from cicada.platform.llm.types import SystemMessage, ToolMessage, UserMessage
from tests.assistant.support import (
    BASE,
    Env,
    GatedChatModel,
    RecordReminderView,
    make_env,
    parse_sse,
)
from tests.assistant.test_web_search import FakeJudge, FakeWebSearch
from tests.conftest import ClientFactory

pytestmark = pytest.mark.usefixtures("database")


def envelope(response: httpx.Response, status: int, code: str) -> Any:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"code", "message", "data", "requestId"}
    assert body["code"] == code
    assert body["requestId"]
    return body["data"]


def pieces(value: str, count: int = 4) -> list[str]:
    """fake provider 把回答切成 4 段增量。"""
    size = max(1, math.ceil(len(value) / count))
    return [value[i : i + size] for i in range(0, len(value), size)]


@pytest.fixture
async def env(client_factory: ClientFactory) -> Any:
    async with make_env(client_factory) as e:
        yield e


async def test_create_list_detail(env: Env) -> None:
    created = envelope(await env.client.post(BASE, json={}), 201, "OK")
    assert created["title"] is None
    assert created["model"] == {"provider": "fake", "name": "fake-chat"}
    assert created["createdAt"] == "2026-12-07T13:05:00Z"
    assert created["lastTurnAt"] is None
    assert isinstance(created["id"], str)
    # 请求体可以为空
    empty = envelope(await env.client.post(BASE), 201, "OK")
    assert int(empty["id"]) > int(created["id"])

    env.fake.script(["你好呀"])
    await env.ask(created["id"], "你好")
    page = envelope(await env.client.get(BASE, params={"page": 1, "pageSize": 10}), 200, "OK")
    assert page["total"] == 2
    assert (page["page"], page["pageSize"]) == (1, 10)
    first = page["items"][0]
    assert first["id"] == created["id"]
    assert first["title"] == "跑步次数"  # 后台生成的标题（FakeTitles）
    assert first["turnCount"] == 1
    assert first["preview"] == "你好呀"
    assert first["lastTurnAt"] == "2026-12-07T13:05:00Z"
    assert page["items"][1]["lastTurnAt"] is None

    detail = envelope(await env.client.get(f"{BASE}/{created['id']}"), 200, "OK")
    assert detail["hasMoreTurns"] is False
    assert detail["title"] == "跑步次数"
    [turn] = detail["turns"]
    assert turn["status"] == "completed"
    assert turn["userText"] == "你好"
    assert turn["answer"] == "你好呀"
    assert turn["tools"] == []
    assert turn["citations"] == []
    assert turn["reminders"] == []
    assert turn["error"] is None
    assert turn["startedAt"] == "2026-12-07T13:05:00Z"
    assert turn["finishedAt"] == "2026-12-07T13:05:00Z"


async def test_not_found_and_validation_errors(env: Env) -> None:
    envelope(await env.client.get(f"{BASE}/999"), 404, "CONVERSATION_NOT_FOUND")
    envelope(await env.client.get(f"{BASE}/999/turns"), 404, "CONVERSATION_NOT_FOUND")
    envelope(await env.send("999", "你好"), 404, "CONVERSATION_NOT_FOUND")
    envelope(await env.client.get(f"{BASE}/abc"), 400, "INVALID_ARGUMENT")
    cid = await env.create_conversation()
    envelope(await env.send(cid, "   "), 400, "INVALID_ARGUMENT")
    envelope(await env.send(cid, "长" * 8001), 400, "INVALID_ARGUMENT")
    envelope(
        await env.send(cid, "你好", {"Idempotency-Key": "not-a-uuid"}), 400, "INVALID_ARGUMENT"
    )
    envelope(await env.client.post(f"{BASE}/{cid}/turns/999/cancel"), 404, "TURN_NOT_FOUND")


async def test_sse_event_sequence(env: Env) -> None:
    """§11 用例 1、2：事件顺序精确断言；引用在 `]` 到达后立即发出。"""
    env.records.add(123, "周六跑步", "周六早上跑了 5 公里，配速 6'10\"")
    answer = "你上周跑了一次步[#123]"
    env.fake.script([make_tool_call("search_records", {"query": "跑步"}, "c1"), answer])
    cid = await env.create_conversation()
    events = await env.ask(cid, "我上周跑了几次步？")
    turn_id = events[0][1]["turnId"]
    texts = [("text", {"delta": p}) for p in pieces(answer)]
    citation = (
        "citation",
        {
            "recordId": "123",
            "kind": "text",
            "title": "周六跑步",
            "snippet": "周六早上跑了 5 公里，配速 6'10\"",
            "createdAt": "2026-12-07T13:05:00Z",
        },
    )
    done = events[-1]
    assert events == [
        ("turn", {"conversationId": cid, "turnId": turn_id}),
        ("thinking", {}),
        ("tool_start", {"callId": "c1", "name": "search_records", "label": "正在检索记录：跑步"}),
        ("tool_end", {"callId": "c1", "name": "search_records", "ok": True}),
        ("thinking", {}),
        *texts,
        citation,
        done,
    ]
    assert done[0] == "done"
    assert set(done[1]) == {"messageId", "usage"}
    assert set(done[1]["usage"]) == {"inputTokens", "cacheHitTokens", "outputTokens"}
    assert done[1]["usage"]["inputTokens"] > 0

    detail = envelope(await env.client.get(f"{BASE}/{cid}"), 200, "OK")
    [turn] = detail["turns"]
    assert turn["answer"] == answer
    assert turn["tools"] == [{"name": "search_records", "label": "正在检索记录：跑步", "ok": True}]
    assert turn["citations"] == [citation[1]]


async def test_default_fake_rules_end_to_end(env: Env) -> None:
    """不注入脚本：fake 按默认规则检索、再引用第一条记录回答。"""
    env.records.add(42, "读书笔记", "《置身事内》读书笔记")
    cid = await env.create_conversation()
    events = await env.ask(cid, "置身事内")
    names = [e for e, _ in events]
    assert names[:4] == ["turn", "thinking", "tool_start", "tool_end"]
    assert events[names.index("citation")][1]["recordId"] == "42"
    assert names[-1] == "done"
    body = "".join(d["delta"] for e, d in events if e == "text")
    assert body.startswith(FAKE_ANSWER_PREFIX)
    assert "[#42]" in body


async def test_reminder_event_matches_detail(env: Env) -> None:
    """§11 用例 4、5：时间在过去 → REMINDER_IN_PAST，改正后创建；reminder 事件与详情里的结构一致。"""
    env.fake.script(
        [
            make_tool_call(
                "create_reminder",
                {"title": "给妈妈打电话", "fire_at": "2026-12-07T08:00:00+08:00"},
                "c1",
            ),
            make_tool_call(
                "create_reminder",
                {"title": "给妈妈打电话", "fire_at": "2026-12-08T09:00:00+08:00"},
                "c2",
            ),
            "好的，明天（12 月 8 日 星期二）上午 9:00 提醒你给妈妈打电话。",
        ]
    )
    cid = await env.create_conversation()
    events = await env.ask(cid, "明天提醒我给妈妈打电话")
    tool_ends = [d for e, d in events if e == "tool_end"]
    assert [d["ok"] for d in tool_ends] == [False, True]
    reminders = [d for e, d in events if e == "reminder"]
    assert len(reminders) == 1
    reminder = reminders[0]
    assert reminder["title"] == "给妈妈打电话"
    assert reminder["nextFireAt"] == "2026-12-08T01:00:00Z"
    assert reminder["rrule"] is None
    detail = envelope(await env.client.get(f"{BASE}/{cid}"), 200, "OK")
    assert detail["turns"][0]["reminders"] == [reminder]
    # reminders 那边：source=chat，sourceMessageId 是本步助手消息
    created = envelope(
        await env.client.get(f"/api/v1/reminders/{reminder['reminderId']}"), 200, "OK"
    )
    assert created["source"] == "chat"
    assert created["sourceMessageId"] is not None
    async with env.parts.uow() as uow:
        [turn] = (await uow.turns.page(int(cid), 0, 10))[0]
        messages = await uow.messages.for_turns([turn.id or 0])
    assistant_ids = [str(m.id) for m in messages if m.role == "assistant" and m.step == 2]
    assert created["sourceMessageId"] == assistant_ids[0]
    tool_messages = [m for m in messages if m.role == "tool"]
    assert '"error":"REMINDER_IN_PAST"' in tool_messages[0].text


async def test_model_error_event(env: Env) -> None:
    env.fake.script([ProviderUnavailableError("挂了", provider="fake")])
    cid = await env.create_conversation()
    response = await env.send(cid, "你好", {"X-Request-Id": "req-model-down"})
    events = parse_sse(response.text)
    await env.parts.supervisor.drain()
    assert [e for e, _ in events] == ["turn", "error"]
    assert events[-1][1] == {
        "code": "MODEL_UNAVAILABLE",
        "message": "模型暂时不可用，请稍后重试或新建对话",
        "requestId": "req-model-down",
    }
    detail = envelope(await env.client.get(f"{BASE}/{cid}"), 200, "OK")
    [turn] = detail["turns"]
    assert turn["status"] == "failed"
    assert turn["answer"] == ""
    assert turn["error"]["code"] == "MODEL_UNAVAILABLE"
    # 重试（用同样的文字发起新的一轮）照常进行
    env.fake.script(["好了"])
    events = await env.ask(cid, "你好")
    assert events[-1][0] == "done"


async def test_turn_in_progress_and_idempotency(env: Env, database: Database) -> None:
    """§11 用例 11（接口层）：已有进行中的轮次 → 409 TURN_IN_PROGRESS；同一个幂等键 → 409 CONFLICT。"""
    cid = await env.create_conversation()
    key = "8f3c0d2e-1111-4a5b-9c7d-0123456789ab"
    env.fake.script(["第一轮"])
    response = await env.send(cid, "第一问", {"Idempotency-Key": key})
    assert response.status_code == 200
    await env.parts.supervisor.drain()
    turn_id = parse_sse(response.text)[0][1]["turnId"]
    data = envelope(
        await env.send(cid, "第一问", {"Idempotency-Key": key.upper()}), 409, "CONFLICT"
    )
    assert data == {"turnId": turn_id}

    # 造一个进行中的轮次（心跳新鲜）
    async with database.transaction() as session:
        await session.execute(
            text(
                "INSERT INTO turns (conversation_id, status, system_prompt, tools_digest, heartbeat_at) "
                "VALUES (:cid, 'running', 's', 'd', :now)"
            ),
            {"cid": int(cid), "now": env.clock.now()},
        )
    envelope(await env.send(cid, "第二问"), 409, "TURN_IN_PROGRESS")


async def test_model_unavailable_before_stream(env: Env, database: Database) -> None:
    cid = await env.create_conversation()
    async with database.transaction() as session:
        await session.execute(
            text("UPDATE conversations SET model = 'retired-model' WHERE id = :id"),
            {"id": int(cid)},
        )
    data = envelope(await env.send(cid, "你好"), 503, "MODEL_UNAVAILABLE")
    assert data is None


async def test_turns_pagination(env: Env) -> None:
    cid = await env.create_conversation()
    env.fake.script([f"回答{i}" for i in range(1, 6)])
    for i in range(1, 6):
        await env.ask(cid, f"问题{i}")
    page1 = envelope(await env.client.get(f"{BASE}/{cid}/turns", params={"pageSize": 2}), 200, "OK")
    assert (page1["total"], page1["page"], page1["pageSize"]) == (5, 1, 2)
    assert [t["userText"] for t in page1["items"]] == ["问题4", "问题5"]
    page3 = envelope(
        await env.client.get(f"{BASE}/{cid}/turns", params={"page": 3, "pageSize": 2}), 200, "OK"
    )
    assert [t["userText"] for t in page3["items"]] == ["问题1"]
    default = envelope(await env.client.get(f"{BASE}/{cid}/turns"), 200, "OK")
    assert default["pageSize"] == 30
    envelope(
        await env.client.get(f"{BASE}/{cid}/turns", params={"pageSize": 101}),
        400,
        "INVALID_ARGUMENT",
    )


async def test_cancel_running_turn(client_factory: ClientFactory) -> None:
    """停止生成：进行中的轮次 → cancelled，SSE 以 TURN_CANCELLED 结束；之后可以立刻发下一条。"""
    gated = GatedChatModel()
    async with make_env(client_factory, chat_model=gated) as env:
        cid = await env.create_conversation()
        sending = asyncio.create_task(env.send(cid, "慢慢回答"))
        await asyncio.wait_for(gated.entered.wait(), 5)
        detail = envelope(await env.client.get(f"{BASE}/{cid}"), 200, "OK")
        [running] = detail["turns"]
        assert running["status"] == "running"
        data = envelope(
            await env.client.post(f"{BASE}/{cid}/turns/{running['id']}/cancel"), 200, "OK"
        )
        assert data == {"turnId": running["id"], "status": "cancelled"}
        response = await asyncio.wait_for(sending, 5)
        events = parse_sse(response.text)
        assert [e for e, _ in events] == ["turn", "error"]
        assert events[-1][1]["code"] == "TURN_CANCELLED"
        detail = envelope(await env.client.get(f"{BASE}/{cid}"), 200, "OK")
        assert detail["turns"][0]["status"] == "cancelled"
        assert detail["turns"][0]["error"] == {"code": "TURN_CANCELLED", "message": "已停止生成"}
        # 再次停止：返回当前状态，不报错
        data = envelope(
            await env.client.post(f"{BASE}/{cid}/turns/{running['id']}/cancel"), 200, "OK"
        )
        assert data["status"] == "cancelled"
        # 下一条：被停止的一轮不进上下文
        gated.gate.set()
        env.fake.script(["第二轮"])
        events = await env.ask(cid, "第二问")
        assert events[-1][0] == "done"
        last = env.fake.requests[-1]
        assert [type(m).__name__ for m in last.messages] == ["SystemMessage", "UserMessage"]


async def test_scripted_reasoning_reply(env: Env) -> None:
    env.fake.script([FakeReply(text="答", reasoning="自定义思考")])
    cid = await env.create_conversation()
    events = await env.ask(cid, "问")
    assert [e for e, _ in events] == ["turn", "thinking", "text", "done"]


async def test_records_adapter_paths(env: Env) -> None:
    """§11 用例 3：引用历史轮次的记录 → 经 agent.read 补全；不存在的 id 不发事件。get_record、save_record。"""
    env.records.add(123, None, "十一月二日跑了五公里，配速六分十秒")
    env.fake.script(
        [
            make_tool_call("get_record", {"id": "404"}, "c1"),
            make_tool_call("save_record", {"text": "车停在 B2-17", "tags": ["停车"]}, "c2"),
            "上次说的记录 [#123]，还有 [#404]。",
        ]
    )
    cid = await env.create_conversation()
    events = await env.ask(cid, "记一下车位，再看看之前那条")
    assert [d["ok"] for e, d in events if e == "tool_end"] == [False, True]
    citations = [d for e, d in events if e == "citation"]
    assert citations == [
        {
            "recordId": "123",
            "kind": "text",
            "title": "十一月二日跑了五公里，配速六分十秒",
            "snippet": "十一月二日跑了五公里，配速六分十秒",
            "createdAt": "2026-12-07T13:05:00Z",
        }
    ]
    assert env.records.captured == [("车停在 B2-17", ["停车"], "chat")]
    async with env.parts.uow() as uow:
        [turn], _ = await uow.turns.page(int(cid), 0, 1)
        messages = await uow.messages.for_turns([turn.id or 0])
    results = [m.text for m in messages if m.role == "tool"]
    assert '"error":"RECORD_NOT_FOUND"' in results[0]
    assert '"id":"500"' in results[1]
    async with env.parts.uow() as uow:
        assert (await uow.turns.get(turn.id or 0)).citations[0].record_id == "123"


async def test_record_reminders_reach_the_model(env: Env) -> None:
    """记录已经创建的提醒经 agent.search / agent.read 导出，随工具结果发给模型（用户时区），
    系统提示词要求不再重复询问或创建。"""
    fire = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    env.records.add(
        77,
        "整理黄山的照片",
        "下周三晚上八点提醒我整理黄山的照片",
        reminders=[
            RecordReminderView(
                reminder_id=45,
                title="整理黄山的照片",
                status="active",
                fire_at=fire,
                next_fire_at=fire,
                rrule=None,
                auto=True,
            )
        ],
    )
    env.fake.script(
        [
            make_tool_call("search_records", {"query": "黄山"}, "c1"),
            make_tool_call("get_record", {"id": "77"}, "c2"),
            "这个提醒已经设好了：12 月 16 日（星期三）20:00 提醒你整理黄山的照片 [#77]。",
        ]
    )
    cid = await env.create_conversation()
    events = await env.ask(cid, "黄山照片那条记录怎么样了？")
    assert [d["ok"] for e, d in events if e == "tool_end"] == [True, True]
    assert events[-1][0] == "done"
    expected = [
        {
            "id": "45",
            "summary": "整理黄山的照片 · 2026-12-16 20:00 星期三 · 进行中",
            "status": "active",
            "auto": True,
        }
    ]
    request = env.fake.requests[-1]
    system = next(m for m in request.messages if isinstance(m, SystemMessage))
    assert "remindersCreated" in system.content
    searched, read = (json.loads(m.content) for m in request.messages if isinstance(m, ToolMessage))
    assert searched["results"][0]["remindersCreated"] == expected
    assert read["remindersCreated"] == expected


async def test_context_too_long_shrinks_history_to_recent_turns(
    env: Env, database: Database
) -> None:
    """模型报告上下文超长：本轮失败（CONTEXT_TOO_LONG），历史起点前移到最近 5 轮，重试时只带这 5 轮。"""
    cid = await env.create_conversation()
    for index in range(7):
        env.fake.script([f"回答{index}"])
        events = await env.ask(cid, f"问题{index}")
        assert events[-1][0] == "done"

    env.fake.script([ContextTooLongError("maximum context length exceeded", provider="fake")])
    events = parse_sse((await env.send(cid, "问题7")).text)
    await env.parts.supervisor.drain()
    assert events[-1][0] == "error"
    assert events[-1][1]["code"] == "CONTEXT_TOO_LONG"

    env.fake.script(["好了"])
    events = await env.ask(cid, "问题8")
    assert events[-1][0] == "done"
    request = env.fake.requests[-1]
    user_texts = [str(m.content) for m in request.messages if isinstance(m, UserMessage)]
    joined = "\n".join(user_texts)
    assert "问题8" in joined
    for kept in ("问题2", "问题3", "问题4", "问题5", "问题6"):
        assert kept in joined
    for dropped in ("问题0", "问题1", "问题7"):
        assert dropped not in joined


async def test_approval_over_http(client_factory: ClientFactory) -> None:
    """搜索词里有手机号：SSE 发 approval，会话详情里能看到待确认，点「允许」后接着搜完。"""
    search = FakeWebSearch()
    async with make_env(client_factory, web_search=search, privacy_judge=FakeJudge()) as env:
        cid = await env.create_conversation()
        env.fake.script(
            [make_tool_call("web_search", {"query": "13812345678 归属地"}, "w1"), "是合肥的号码"]
        )
        sending = asyncio.create_task(env.send(cid, "我记的那个号码是哪里的"))
        running = None
        for _ in range(500):
            detail = envelope(await env.client.get(f"{BASE}/{cid}"), 200, "OK")
            running = detail["turns"][0] if detail["turns"] else None
            if running is not None and running["pendingApprovals"]:
                break
            await asyncio.sleep(0.01)
        assert running is not None
        [pending] = running["pendingApprovals"]
        assert pending["callId"] == "w1"
        assert pending["items"] == [{"text": "13812345678", "kind": "手机号"}]
        url = f"{BASE}/{cid}/turns/{running['id']}/approvals/w1"
        data = envelope(await env.client.post(url, json={"allow": True}), 200, "OK")
        assert data == {"callId": "w1", "outcome": "allowed"}
        envelope(await env.client.post(url, json={"allow": False}), 409, "APPROVAL_NOT_PENDING")
        response = await asyncio.wait_for(sending, 5)
        names = [e for e, _ in parse_sse(response.text)]
        assert names.index("approval") < names.index("approval_end") < names.index("tool_end")
        assert names[-1] == "done"
        assert [q for q, _ in search.queries] == ["13812345678 归属地"]
        detail = envelope(await env.client.get(f"{BASE}/{cid}"), 200, "OK")
        assert detail["turns"][0]["pendingApprovals"] == []
