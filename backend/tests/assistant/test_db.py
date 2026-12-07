"""真实数据库：仓储、请求可重建（黄金测试）、思考内容回传、失败轮次排除、并发互斥、过期回收、
客户端断开、标题生成、数据导出。对应 §11 用例 7、8、11、12、13、15、17。"""

import asyncio
import json
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from cicada.assistant.adapters.api.sse import stream_turn
from cicada.assistant.adapters.llm.chat_model import to_chat_request
from cicada.assistant.app.session_log import SessionLog, rebuild_requests
from cicada.assistant.app.start_turn import StartTurnCommand
from cicada.assistant.domain.errors import TurnInProgressError
from cicada.assistant.domain.model import (
    LogMessage,
    Role,
    StopReason,
    ToolCall,
    TurnStatus,
    Usage,
)
from cicada.platform.db import Database
from cicada.platform.llm import AssistantMessage, ToolMessage
from cicada.platform.llm.errors import ProviderUnavailableError
from cicada.platform.llm.fake import FakeReply, make_tool_call
from tests.assistant.support import BASE, NOW, Env, GatedChatModel, make_env
from tests.conftest import ClientFactory

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture
async def env(client_factory: ClientFactory) -> Any:
    async with make_env(client_factory) as e:
        yield e


async def turn_ids(env: Env, cid: str) -> list[int]:
    async with env.parts.uow() as uow:
        return [t.id or 0 for t in await uow.turns.all_for(int(cid))]


async def test_requests_can_be_rebuilt_from_database(env: Env) -> None:
    """用例 15：每次发给模型的请求，与只用数据库重建出来的请求逐字段相同。"""
    env.records.add(7, "跑步", "周六跑了 5 公里")
    env.fake.script(
        [
            FakeReply(
                reasoning="先查一下",
                tool_calls=(
                    make_tool_call("search_records", {"query": "跑步"}, "c1"),
                    make_tool_call("get_record", {"id": "7"}, "c2"),
                ),
            ),
            FakeReply(text="你跑了 5 公里 [#7]", reasoning="整理"),
            make_tool_call("list_reminders", {}, "c3"),
            "你没有提醒。",
        ]
    )
    cid = await env.create_conversation()
    await env.ask(cid, "我跑了多少？")
    await env.ask(cid, "我有什么提醒？")
    sent = [c.request for c in env.fake.calls if c.mode == "stream"]
    assert len(sent) == 4

    parts = env.parts
    rebuilt = []
    log = SessionLog(parts.uow)
    async with parts.uow() as uow:
        conversation = await uow.conversations.get(int(cid))
        turns = await uow.turns.all_for(int(cid))
    for turn in turns:
        history = await log.context(int(cid), conversation.context_start_turn_id, turn.id or 0)
        rebuilt += rebuild_requests(
            binding=conversation.binding,
            turn=turn,
            history=history,
            turn_messages=await log.turn_messages(turn.id or 0),
            tools=parts.components.tools.definitions,
            max_output_tokens=parts.loop_settings.max_output_tokens,
            max_steps=parts.loop_settings.max_steps,
        )
    assert [to_chat_request(r) for r in rebuilt] == sent
    assert all(t.tools_digest == parts.components.tools.digest for t in turns)


async def test_reasoning_content_round_trip(env: Env) -> None:
    """用例 7：第二轮请求里，第一轮助手消息的 reasoning_content 与日志逐字相同。"""
    env.fake.script(
        [
            FakeReply(
                reasoning="第一步的思考\n带换行",
                tool_calls=(make_tool_call("search_records", {"query": "x"}, "c1"),),
            ),
            FakeReply(reasoning="第二步的思考", text="没找到"),
            "第二轮",
        ]
    )
    cid = await env.create_conversation()
    await env.ask(cid, "第一问")
    await env.ask(cid, "第二问")
    first_turn = (await turn_ids(env, cid))[0]
    logged = [
        m.reasoning_content
        for m in await SessionLog(env.parts.uow).turn_messages(first_turn)
        if m.role is Role.ASSISTANT
    ]
    second = env.fake.requests[-1]
    sent = [m.reasoning_content for m in second.messages if isinstance(m, AssistantMessage)]
    assert sent == logged == ["第一步的思考\n带换行", "第二步的思考"]
    # 只调用工具的助手消息正文为空（模型层按协议发空字符串）
    first_assistant = next(m for m in second.messages if isinstance(m, AssistantMessage))
    assert first_assistant.content is None
    assert [m.tool_call_id for m in second.messages if isinstance(m, ToolMessage)] == ["c1"]


async def test_failed_turn_is_excluded(env: Env) -> None:
    """用例 8：第一轮模型报错后，第二轮的请求里没有第一轮的任何消息。"""
    env.fake.script(
        [
            make_tool_call("search_records", {"query": "x"}, "c1"),
            ProviderUnavailableError("超时", provider="fake"),
            "第二轮回答",
        ]
    )
    cid = await env.create_conversation()
    events = await env.ask(cid, "第一问")
    assert events[-1][0] == "error"
    await env.ask(cid, "第二问")
    second = env.fake.requests[-1]
    assert [type(m).__name__ for m in second.messages] == ["SystemMessage", "UserMessage"]
    assert "第二问" in str(second.messages[1])
    async with env.parts.uow() as uow:
        first = await uow.turns.get((await turn_ids(env, cid))[0])
    assert (first.status, first.stop_reason, first.error_code) == (
        TurnStatus.FAILED,
        StopReason.MODEL_ERROR,
        "MODEL_UNAVAILABLE",
    )


async def test_concurrent_start_only_one_wins(env: Env) -> None:
    """用例 11：两个请求同时到达，一个成功，一个 TURN_IN_PROGRESS（数据库唯一索引保证）。"""
    cid = int(await env.create_conversation())
    results = await asyncio.gather(
        env.parts.start_turn(StartTurnCommand(cid, "甲")),
        env.parts.start_turn(StartTurnCommand(cid, "乙")),
        return_exceptions=True,
    )
    errors = [r for r in results if isinstance(r, BaseException)]
    assert len(errors) == 1
    assert isinstance(errors[0], TurnInProgressError)


async def test_stale_running_turn_is_reclaimed(env: Env, database: Database) -> None:
    """用例 13：心跳超时的 running 轮次在下次发消息时被标为 failed / interrupted。"""
    cid = int(await env.create_conversation())
    started = await env.parts.start_turn(StartTurnCommand(cid, "进程崩了"))
    async with database.transaction() as session:
        await session.execute(
            text("UPDATE turns SET heartbeat_at = :old WHERE id = :id"),
            {"old": NOW.replace(hour=12), "id": started.turn_id},
        )
    env.fake.script(["好的"])
    events = await env.ask(str(cid), "再问一次")
    assert events[-1][0] == "done"
    async with env.parts.uow() as uow:
        stale = await uow.turns.get(started.turn_id)
    assert (stale.status, stale.stop_reason) == (TurnStatus.FAILED, StopReason.INTERRUPTED)


async def test_startup_reclaims_stale_turns(
    client_factory: ClientFactory, database: Database
) -> None:
    async with database.transaction() as session:
        await session.execute(
            text("INSERT INTO conversations (provider, model) VALUES ('fake', 'fake-chat')")
        )
        await session.execute(
            text(
                "INSERT INTO turns (conversation_id, status, system_prompt, tools_digest, heartbeat_at) "
                "VALUES (1, 'running', 's', 'd', :old)"
            ),
            {"old": NOW.replace(hour=1)},
        )
    async with make_env(client_factory) as env, env.parts.uow() as uow:
        turn = await uow.turns.get(1)
    assert (turn.status, turn.stop_reason) == (TurnStatus.FAILED, StopReason.INTERRUPTED)


async def test_client_disconnect_turn_still_completes(env: Env) -> None:
    """用例 12：订阅者断开后，后台任务仍然跑完，轮次 completed，消息完整入库。"""
    env.records.add(3, "读书", "读完了《置身事内》")
    env.fake.script([make_tool_call("search_records", {"query": "读书"}, "c1"), "你读完了 [#3]"])
    cid = int(await env.create_conversation())
    started = await env.parts.start_turn(StartTurnCommand(cid, "我读完了什么书？"))
    subscription = env.parts.supervisor.launch(started)
    stream = stream_turn(started, subscription)
    first = await anext(stream)
    assert first.startswith(b"event: turn\n")
    await stream.aclose()  # 客户端断开
    assert subscription.closed
    await env.parts.supervisor.drain()
    async with env.parts.uow() as uow:
        turn = await uow.turns.get(started.turn_id)
        messages = await uow.messages.for_turns([started.turn_id])
    assert turn.status is TurnStatus.COMPLETED
    assert [m.role for m in messages] == [Role.USER, Role.ASSISTANT, Role.TOOL, Role.ASSISTANT]
    assert [c.record_id for c in turn.citations] == ["3"]


async def test_sse_ping_while_idle(client_factory: ClientFactory) -> None:
    gated = GatedChatModel()
    async with make_env(client_factory, chat_model=gated) as env:
        cid = int(await env.create_conversation())
        started = await env.parts.start_turn(StartTurnCommand(cid, "想很久"))
        stream = stream_turn(started, env.parts.supervisor.launch(started), ping_interval=0.01)
        assert (await anext(stream)).startswith(b"event: turn")
        assert await anext(stream) == b": ping\n\n"
        gated.gate.set()
        chunks = [chunk async for chunk in stream if not chunk.startswith(b":")]
        assert chunks[-1].startswith(b"event: done")


async def test_title_generated_with_fast_role(
    client_factory: ClientFactory, database: Database
) -> None:
    """用例 17：第一轮后先有草稿标题，后台用 fast 角色生成后变为 auto；调用照常记入 llm_calls。"""
    async with make_env(client_factory, real_titles=True) as env:
        env.fake.script(["你上周跑了 3 次。", "「跑步次数」"])
        cid = await env.create_conversation()
        await env.ask(cid, "我上周跑了几次步？")
        detail = (await env.client.get(f"{BASE}/{cid}")).json()["data"]
        assert detail["title"] == "跑步次数"
        title_call = env.fake.calls[-1]
        assert title_call.mode == "complete"
        assert "我上周跑了几次步？" in str(title_call.request.messages[-1])
        async with database.transaction() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT purpose, conversation_id, turn_id, step FROM llm_calls ORDER BY id"
                    )
                )
            ).all()
            source = await session.scalar(
                text("SELECT title_source FROM conversations WHERE id = :id"), {"id": int(cid)}
            )
        assert source == "auto"
        assert [r.purpose for r in rows] == ["assistant.step", "assistant.title"]
        assert rows[0].conversation_id == int(cid)
        assert rows[0].step == 1
        # 用户改过的标题不被覆盖
        async with database.transaction() as session:
            await session.execute(
                text(
                    "UPDATE conversations SET title = '我的', title_source = 'user' WHERE id = :id"
                ),
                {"id": int(cid)},
            )
        assert not await env.parts.generate_title(int(cid), "问", "答")


async def test_messages_are_append_only(env: Env, database: Database) -> None:
    env.fake.script(["答"])
    cid = await env.create_conversation()
    await env.ask(cid, "问")
    with pytest.raises(DBAPIError, match="append-only"):
        async with database.transaction() as session:
            await session.execute(text("UPDATE messages SET step = 9"))
    with pytest.raises(DBAPIError, match="append-only"):
        async with database.transaction() as session:
            await session.execute(text("DELETE FROM messages"))


async def test_repository_queries(env: Env) -> None:
    """列表排序和预览、轮次字符数（截断估算用）。"""
    env.fake.script(
        ["第一个会话的回答", ProviderUnavailableError("x", provider="fake"), "第三个会话的回答"]
    )
    first = await env.create_conversation()
    second = await env.create_conversation()
    third = await env.create_conversation()
    empty = await env.create_conversation()
    await env.ask(first, "一")
    env.clock.advance(timedelta(minutes=1))
    await env.ask(second, "二")
    env.clock.advance(timedelta(minutes=1))
    await env.ask(third, "三")
    async with env.parts.uow() as uow:
        items, total = await uow.conversations.page(0, 10)
    assert total == 4
    assert [str(i.conversation.id) for i in items] == [third, second, first, empty]
    assert [i.preview for i in items] == ["第三个会话的回答", None, "第一个会话的回答", None]
    assert [i.turn_count for i in items] == [1, 1, 1, 0]

    turn_id = (await turn_ids(env, first))[0]
    async with env.parts.uow() as uow:
        sizes = await uow.turns.completed_sizes(int(first), None, turn_id + 1000)
        messages = await uow.messages.for_turns([turn_id])
    assert [s.turn_id for s in sizes] == [turn_id]
    assert sizes[0].chars == sum(m.chars() for m in messages)


async def test_message_round_trip(env: Env) -> None:
    cid = int(await env.create_conversation())
    started = await env.parts.start_turn(StartTurnCommand(cid, "问"))
    log = SessionLog(env.parts.uow)
    saved = await log.append(
        LogMessage(
            conversation_id=cid,
            turn_id=started.turn_id,
            step=1,
            role=Role.ASSISTANT,
            text="",
            reasoning_content="想",
            tool_calls=(ToolCall("c1", "search_records", '{"query":"x"}'),),
            usage=Usage(10, 2, 3, 1),
            meta={"toolChoice": "auto", "finishReason": "tool_calls"},
        )
    )
    [user, again] = await log.turn_messages(started.turn_id)
    assert again == saved
    assert again.usage == Usage(10, 2, 3, 1)
    assert user.meta["userText"] == "问"
    assert user.meta["timezone"] == "Asia/Shanghai"
    assert user.meta["now"] == "2026-12-07T13:05:00Z"


async def test_data_export_dump(env: Env) -> None:
    env.records.add(9, "体检", "体检报告")
    env.fake.script(
        [
            make_tool_call("search_records", {"query": "体检"}, "c1"),
            make_tool_call(
                "create_reminder", {"title": "复查", "fire_at": "2026-12-20T09:00:00+08:00"}, "c2"
            ),
            "体检报告在这 [#9]，已设提醒。",
        ]
    )
    cid = await env.create_conversation()
    await env.ask(cid, "体检报告呢？提醒我复查")
    files = dict(await env.parts.export())
    assert set(files) == {f"conversations/2026-12/{cid}.md", "conversations/conversations.json"}
    markdown = files[f"conversations/2026-12/{cid}.md"].decode()
    assert "# 跑步次数" in markdown
    assert "## 第 1 轮 · 2026-12-07 21:05 星期一（已完成）" in markdown
    assert "**我**：体检报告呢？提醒我复查" in markdown
    assert "**Cicada**：体检报告在这 [#9]，已设提醒。" in markdown
    assert "- [#9] 体检" in markdown
    assert "- 复查（2026-12-20 09:00 星期日）" in markdown
    document = json.loads(files["conversations/conversations.json"])
    [conversation] = document["conversations"]
    assert conversation["id"] == cid
    [turn] = conversation["turns"]
    assert turn["status"] == "completed"
    assert [m["role"] for m in turn["messages"]] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "tool",
        "assistant",
    ]
    assert turn["messages"][1]["toolCalls"][0]["name"] == "search_records"
    assert turn["citations"][0]["recordId"] == "9"
    assert turn["reminders"][0]["title"] == "复查"
