"""agent 循环（内存版仓储 + 脚本化模型）：多步工具调用、并发、超步数、参数错误、工具报错、模型报错、
停止、引用、提醒事件、标题、历史截断。对应 §11 用例 1–10、14、17。"""

import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from cicada.assistant.app.cancel_turn import CancelTurn
from cicada.assistant.app.kernel.components import AgentComponents
from cicada.assistant.app.kernel.context import LoopSettings, TurnContext
from cicada.assistant.app.kernel.events import (
    CitationFound,
    ReminderChanged,
    TextChunk,
    Thinking,
    ToolFinished,
    ToolStarted,
    TurnDone,
    TurnFailed,
)
from cicada.assistant.app.kernel.loop import LIMIT_NOTICE
from cicada.assistant.app.kernel.tools import ToolPermission, ToolResult, make_tool
from cicada.assistant.app.ports import RecordReminder
from cicada.assistant.app.prompts import BASE_PROMPT
from cicada.assistant.app.run_turn import EMPTY_NOTE, LENGTH_NOTE, TurnControl
from cicada.assistant.app.start_turn import StartTurnCommand
from cicada.assistant.app.supervisor import TurnSupervisor
from cicada.assistant.app.tools.reminders import CancelReminderArgs
from cicada.assistant.domain.errors import ModelRequestError, ModelUnavailableError
from cicada.assistant.domain.model import Role, StopReason, TitleSource, TurnStatus, Usage
from tests.assistant.fakes import NOW, Harness, ScriptedChatModel, Step, StoredRecord, call

RUN = StoredRecord(
    "123", "text", "周六跑步", "周六早上跑了 5 公里，配速 6'10\"", NOW - timedelta(days=5)
)


def names(events: Sequence[object]) -> list[str]:
    return [type(e).__name__ for e in events]


async def test_chat_single_step() -> None:
    """用例 1：闲聊，一步结束。"""
    harness = Harness(
        ScriptedChatModel([Step(text=["你好", "，有什么可以帮你？"], reasoning="想想")])
    )
    cid = await harness.new_conversation()
    run = await harness.ask("你好", cid)
    assert run.events == [
        Thinking(),
        TextChunk("你好"),
        TextChunk("，有什么可以帮你？"),
        TurnDone(
            message_id=run.outcome.message_id, usage=Usage(input_tokens=100, output_tokens=10)
        ),
    ]
    assert run.outcome.status is TurnStatus.COMPLETED
    assert run.outcome.stop_reason is StopReason.FINAL
    turn = harness.store.turns[run.started.turn_id]
    assert (turn.status, turn.stop_reason, turn.steps) == (
        TurnStatus.COMPLETED,
        StopReason.FINAL,
        1,
    )
    request = harness.model.requests[0]
    assert request.system == BASE_PROMPT
    assert request.tool_choice == "auto"
    assert request.tools[0].name == "search_records"
    assert [m.role for m in request.messages] == [Role.USER]
    assert request.messages[0].text.startswith("<context>\n当前时间：2026-12-07 21:05 星期一")
    assert request.messages[0].meta["userText"] == "你好"
    messages = harness.turn_messages(run.started.turn_id)
    assert [(m.role, m.step) for m in messages] == [(Role.USER, 0), (Role.ASSISTANT, 1)]
    assert messages[1].reasoning_content == "想想"
    assert messages[1].meta == {"toolChoice": "auto", "finishReason": "stop"}
    assert [e.type for e in harness.events_log.events] == [
        "assistant.turn.started",
        "assistant.turn.completed",
    ]


async def test_search_then_answer_with_citations() -> None:
    """用例 2：检索后回答；引用切在两个增量里也能识别，同一 id 只发一次，查不到的不发。"""
    model = ScriptedChatModel(
        [
            Step(reasoning="先查", tool_calls=[call("c1", "search_records", {"query": "跑步"})]),
            Step(
                text=["你上周跑了 1 次 [#1", "23]。", "详见 [#123]，另见 [#999]。"],
                reasoning="整理",
            ),
        ]
    )
    harness = Harness(model, records=[RUN])
    cid = await harness.new_conversation()
    run = await harness.ask("我上周跑了几次步？", cid)
    assert names(run.events) == [
        "Thinking",
        "ToolStarted",
        "ToolFinished",
        "Thinking",
        "TextChunk",
        "TextChunk",
        "CitationFound",
        "TextChunk",
        "TurnDone",
    ]
    assert run.events[1] == ToolStarted("c1", "search_records", "正在检索记录：跑步")
    assert run.events[2] == ToolFinished("c1", "search_records", True)
    citation = run.events[6]
    assert isinstance(citation, CitationFound)
    assert (citation.ref.record_id, citation.ref.title) == ("123", "周六跑步")
    result = harness.tool_results(run.started.turn_id)[0]
    assert result == {
        "results": [
            {
                "id": "123",
                "kind": "text",
                "title": "周六跑步",
                "snippet": "周六早上跑了 5 公里，配速 6'10\"",
                "createdAt": "2026-12-02 21:05 星期三",
            }
        ],
        "count": 1,
    }
    turn = harness.store.turns[run.started.turn_id]
    assert [c.record_id for c in turn.citations] == ["123"]
    completed = harness.events_log.events[-1]
    assert completed.type == "assistant.turn.completed"
    assert completed.data["invalidCitations"] == 1
    assert completed.data["citations"] == 1
    tool_event = harness.events_log.events[1]
    assert tool_event.type == "assistant.tool.called"
    assert tool_event.data["tool"] == "search_records"
    assert tool_event.data["ok"] is True


async def test_no_results_hint() -> None:
    model = ScriptedChatModel(
        [Step(tool_calls=[call("c1", "search_records", {"query": "游泳"})]), Step(text="没有")]
    )
    harness = Harness(model, records=[RUN])
    run = await harness.ask("游泳", await harness.new_conversation())
    assert harness.tool_results(run.started.turn_id)[0]["count"] == 0
    assert "hint" in harness.tool_results(run.started.turn_id)[0]


async def test_create_reminder_emits_event_with_source_message() -> None:
    """用例 4：创建提醒，收到 reminder 事件；source_message_id 是本步助手消息 id。"""
    model = ScriptedChatModel(
        [
            Step(
                tool_calls=[
                    call(
                        "c1",
                        "create_reminder",
                        {"title": "给妈妈打电话", "fire_at": "2026-12-08T09:00:00+08:00"},
                    )
                ]
            ),
            Step(text="好的，明天（12 月 8 日 星期二）上午 9:00 提醒你给妈妈打电话。"),
        ]
    )
    harness = Harness(model)
    run = await harness.ask("明天提醒我给妈妈打电话", await harness.new_conversation())
    changed = [e for e in run.events if isinstance(e, ReminderChanged)]
    assert len(changed) == 1
    assert changed[0].ref.title == "给妈妈打电话"
    assert changed[0].ref.next_fire_at is not None
    assert changed[0].ref.next_fire_at.isoformat() == "2026-12-08T01:00:00+00:00"
    assistant = next(
        m for m in harness.turn_messages(run.started.turn_id) if m.role is Role.ASSISTANT
    )
    assert harness.reminders.created == [("给妈妈打电话", str(assistant.id))]
    assert harness.tool_results(run.started.turn_id)[0] == {
        "id": "1",
        "title": "给妈妈打电话",
        "nextFireAt": "2026-12-08 09:00 星期二",
        "rrule": None,
        "advance": [],
        "nextNoticeAt": None,
        "status": "active",
    }
    assert [r.title for r in harness.store.turns[run.started.turn_id].reminder_refs] == [
        "给妈妈打电话"
    ]


async def test_reminder_in_past_then_corrected() -> None:
    """用例 5：时间在过去 → REMINDER_IN_PAST，模型第二步改正后成功。"""
    model = ScriptedChatModel(
        [
            Step(
                tool_calls=[
                    call(
                        "c1",
                        "create_reminder",
                        {"title": "开会", "fire_at": "2026-12-07T08:00:00+08:00"},
                    )
                ]
            ),
            Step(
                tool_calls=[
                    call(
                        "c2",
                        "create_reminder",
                        {"title": "开会", "fire_at": "2026-12-08T08:00:00+08:00"},
                    )
                ]
            ),
            Step(text="已设好明天 8 点的提醒。"),
        ]
    )
    harness = Harness(model)
    run = await harness.ask("早上 8 点提醒我开会", await harness.new_conversation())
    results = harness.tool_results(run.started.turn_id)
    assert results[0]["error"] == "REMINDER_IN_PAST"
    assert results[1]["status"] == "active"
    assert [e.ok for e in run.events if isinstance(e, ToolFinished)] == [False, True]
    assert run.outcome.status is TurnStatus.COMPLETED


async def test_invalid_arguments_are_returned_to_model() -> None:
    """用例 6：参数 JSON 不合法 / 时间没带时区 → INVALID_ARGUMENT，本轮继续。"""
    model = ScriptedChatModel(
        [
            Step(
                tool_calls=[
                    call("c1", "create_reminder", '{"title": "开会", "fire_at": '),
                    call(
                        "c2", "create_reminder", {"title": "开会", "fire_at": "2026-12-08T09:00:00"}
                    ),
                ]
            ),
            Step(text="请告诉我具体时间。"),
        ]
    )
    harness = Harness(model)
    run = await harness.ask("提醒我开会", await harness.new_conversation())
    results = harness.tool_results(run.started.turn_id)
    assert [r["error"] for r in results] == ["INVALID_ARGUMENT", "INVALID_ARGUMENT"]
    assert "参数不是合法的 JSON" in str(results[0]["message"])
    assert results[1]["message"] == "fire_at：必须带时区偏移，例如 2026-12-08T09:00:00+08:00"
    assert run.events[0] == ToolStarted("c1", "create_reminder", "正在创建提醒")
    assert run.outcome.status is TurnStatus.COMPLETED
    assert harness.reminders.created == []


async def test_max_steps_closing_request() -> None:
    """用例 9：第 20 步最后一条工具结果带 notice；第 21 次请求 tool_choice=none；stop_reason=max_steps。"""
    steps = [
        Step(
            tool_calls=[
                call(f"a{i}", "search_records", {"query": f"q{i}"}),
                call(f"b{i}", "search_records", {"query": f"r{i}"}),
            ]
        )
        for i in range(20)
    ]
    model = ScriptedChatModel([*steps, Step(text="根据已有信息……")])
    harness = Harness(model)
    run = await harness.ask("查个遍", await harness.new_conversation())
    assert len(model.requests) == 21
    assert {r.tool_choice for r in model.requests[:20]} == {"auto"}
    assert model.requests[20].tool_choice == "none"
    assert model.requests[20].tools == model.requests[0].tools
    results = harness.tool_results(run.started.turn_id)
    assert len(results) == 40
    assert results[-1]["notice"] == LIMIT_NOTICE
    assert all("notice" not in r for r in results[:-1])
    assert run.outcome.stop_reason is StopReason.MAX_STEPS
    turn = harness.store.turns[run.started.turn_id]
    assert (turn.status, turn.steps) == (TurnStatus.COMPLETED, 21)
    # 收尾请求能从日志原样看到 notice
    last_tool = [m for m in model.requests[20].messages if m.role is Role.TOOL][-1]
    assert json.loads(last_tool.text)["notice"] == LIMIT_NOTICE


async def test_parallel_reads_and_ordered_writes() -> None:
    """用例 10：同一步两个检索并发执行；结果按 tool_calls 顺序写入日志；写工具按顺序执行。"""
    model = ScriptedChatModel(
        [
            Step(
                tool_calls=[
                    call(
                        "w1",
                        "create_reminder",
                        {"title": "一", "fire_at": "2026-12-08T09:00:00+08:00"},
                    ),
                    call("s1", "search_records", {"query": "跑步"}),
                    call(
                        "w2",
                        "create_reminder",
                        {"title": "二", "fire_at": "2026-12-08T10:00:00+08:00"},
                    ),
                    call("s2", "search_records", {"query": "配速"}),
                ]
            ),
            Step(text="好"),
        ]
    )
    harness = Harness(model, records=[RUN])
    harness.records.delay = 0.05
    run = await harness.ask("都办了", await harness.new_conversation())
    assert harness.records.max_active == 2
    times = [t for _, t in harness.records.searches]
    assert abs(times[0] - times[1]) < 0.04
    assert harness.reminders.order == ["create:一", "create:二"]
    tool_messages = [m for m in harness.turn_messages(run.started.turn_id) if m.role is Role.TOOL]
    assert [m.tool_call_id for m in tool_messages] == ["w1", "s1", "w2", "s2"]
    assert [e.call_id for e in run.events if isinstance(e, ToolStarted)] == ["w1", "s1", "w2", "s2"]
    assert [e.call_id for e in run.events if isinstance(e, ToolFinished)] == [
        "w1",
        "s1",
        "w2",
        "s2",
    ]


async def test_tool_failures_unknown_tool_and_hint() -> None:
    """工具抛异常 → TOOL_FAILED（本轮继续）；第 3 次失败加 hint；未知工具 → UNKNOWN_TOOL。"""
    model = ScriptedChatModel(
        [
            Step(
                tool_calls=[
                    call("a", "search_records", {"query": "x"}),
                    call("u", "launch_rocket", {}),
                ]
            ),
            Step(tool_calls=[call("b", "search_records", {"query": "x"})]),
            Step(tool_calls=[call("c", "search_records", {"query": "x"})]),
            Step(text="检索暂时不可用。"),
        ]
    )
    harness = Harness(model)
    harness.records.fail_with = RuntimeError("数据库挂了")
    run = await harness.ask("查一下", await harness.new_conversation())
    results = harness.tool_results(run.started.turn_id)
    assert [r["error"] for r in results] == [
        "TOOL_FAILED",
        "UNKNOWN_TOOL",
        "TOOL_FAILED",
        "TOOL_FAILED",
    ]
    assert results[0]["message"] == "工具执行失败，请告诉用户稍后再试"
    assert "hint" not in results[2]
    assert results[3]["hint"] == "这个工具已经连续失败，不要再重试，直接告诉用户情况"
    assert run.outcome.status is TurnStatus.COMPLETED


async def test_high_risk_tool_denied() -> None:
    async def handler(turn: TurnContext, args: CancelReminderArgs) -> ToolResult:
        raise AssertionError("不应执行")

    def extra(components: AgentComponents) -> None:
        components.register_tool(
            make_tool(
                name="delete_everything",
                description="危险",
                args_type=CancelReminderArgs,
                permission=ToolPermission.HIGH_RISK,
                label=lambda a: "删除",
                fallback_label="删除",
                handler=handler,
            )
        )

    model = ScriptedChatModel(
        [Step(tool_calls=[call("d", "delete_everything", {"id": "1"})]), Step(text="不行")]
    )
    harness = Harness(model, extra=extra)
    run = await harness.ask("全删了", await harness.new_conversation())
    assert harness.tool_results(run.started.turn_id)[0] == {
        "error": "PERMISSION_DENIED",
        "message": "此操作需要用户批准，当前版本不支持",
    }


async def test_long_tool_result_is_truncated() -> None:
    record = StoredRecord("8", "file", "长文", "字" * 9000, NOW)
    model = ScriptedChatModel(
        [Step(tool_calls=[call("g", "get_record", {"id": "8"})]), Step(text="好")]
    )
    harness = Harness(model, records=[record], settings=LoopSettings(tool_result_max_chars=2000))
    run = await harness.ask("读", await harness.new_conversation())
    message = next(m for m in harness.turn_messages(run.started.turn_id) if m.role is Role.TOOL)
    assert len(message.text) <= 2000
    payload = json.loads(message.text)
    assert payload["truncated"] is True
    assert payload["nextOffset"] == 6000
    assert payload["totalLength"] == 9000


async def test_get_record_not_found() -> None:
    model = ScriptedChatModel(
        [Step(tool_calls=[call("g", "get_record", {"id": "404"})]), Step(text="没有")]
    )
    harness = Harness(model)
    run = await harness.ask("读", await harness.new_conversation())
    assert harness.tool_results(run.started.turn_id)[0]["error"] == "RECORD_NOT_FOUND"


async def test_record_results_include_created_reminders() -> None:
    """记录已经创建的提醒随 search_records / get_record 返回（用户时区），提示词要求不再重复询问。"""
    photos = StoredRecord(
        "77",
        "text",
        "整理黄山的照片",
        "下周三晚上八点提醒我整理黄山的照片",
        NOW,
        reminders=(
            RecordReminder(
                reminder_id="45",
                title="整理黄山的照片",
                status="active",
                fire_at=datetime(2026, 12, 16, 12, 0, tzinfo=UTC),
                next_fire_at=datetime(2026, 12, 16, 12, 0, tzinfo=UTC),
                rrule=None,
                auto=True,
            ),
            RecordReminder(
                reminder_id="46",
                title="备份照片",
                status="cancelled",
                fire_at=datetime(2026, 12, 14, 1, 0, tzinfo=UTC),
                next_fire_at=None,
                rrule="FREQ=WEEKLY;BYDAY=MO",
                auto=False,
            ),
        ),
    )
    model = ScriptedChatModel(
        [
            Step(tool_calls=[call("s", "search_records", {"query": "黄山"})]),
            Step(tool_calls=[call("g", "get_record", {"id": "77"})]),
            Step(text="已经设好了 [#77]"),
        ]
    )
    harness = Harness(model, records=[photos, RUN])
    run = await harness.ask("黄山照片那条记录呢？", await harness.new_conversation())
    expected = [
        {
            "id": "45",
            "summary": "整理黄山的照片 · 2026-12-16 20:00 星期三 · 进行中",
            "status": "active",
            "auto": True,
        },
        {
            "id": "46",
            "summary": "备份照片 · 2026-12-14 09:00 星期一 · 已取消 · 重复：FREQ=WEEKLY;BYDAY=MO",
            "status": "cancelled",
            "auto": False,
        },
    ]
    searched, read = harness.tool_results(run.started.turn_id)
    assert searched["results"] == [
        {
            "id": "77",
            "kind": "text",
            "title": "整理黄山的照片",
            "snippet": "下周三晚上八点提醒我整理黄山的照片",
            "createdAt": "2026-12-07 21:05 星期一",
            "remindersCreated": expected,
        }
    ]
    assert read["remindersCreated"] == expected
    # 没有提醒的记录不带这个字段
    no_reminders = Harness(
        ScriptedChatModel(
            [Step(tool_calls=[call("g", "get_record", {"id": "123"})]), Step(text="好")]
        ),
        records=[RUN],
    )
    plain = await no_reminders.ask("读", await no_reminders.new_conversation())
    assert "remindersCreated" not in no_reminders.tool_results(plain.started.turn_id)[0]
    assert "remindersCreated" in BASE_PROMPT
    assert "不要再问用户要不要设" in BASE_PROMPT


async def test_save_record() -> None:
    model = ScriptedChatModel(
        [
            Step(tool_calls=[call("s", "save_record", {"text": "车停在 B2-17", "tags": ["停车"]})]),
            Step(text="记好了"),
        ]
    )
    harness = Harness(model)
    run = await harness.ask("记一下：车停在 B2-17", await harness.new_conversation())
    assert harness.records.saved == [("车停在 B2-17", ["停车"])]
    assert harness.tool_results(run.started.turn_id)[0] == {
        "id": "1000",
        "status": "saved",
        "note": "已保存，后台会继续整理（标题、标签、提醒识别）",
    }


async def test_update_record() -> None:
    record = StoredRecord(
        "475",
        "link",
        "lm.ikale.io 网站链接",
        "https://lm.ikale.io/",
        NOW,
    )
    model = ScriptedChatModel(
        [
            Step(
                tool_calls=[
                    call(
                        "u",
                        "update_record",
                        {
                            "id": "475",
                            "append_note": "LM Fingerprint Detector，用来检测 API 背后接入的模型",
                            "title": "模型指纹检测工具",
                            "tags": ["工具", "API"],
                        },
                    )
                ]
            ),
            Step(text="已经补到 #475 了"),
        ]
    )
    harness = Harness(model, records=[record])
    run = await harness.ask(
        "给 #475 补一句用途，标题改成模型指纹检测工具，标签加上工具和 API",
        await harness.new_conversation(),
    )
    assert harness.records.updated == [
        (
            "475",
            "LM Fingerprint Detector，用来检测 API 背后接入的模型",
            "模型指纹检测工具",
            ["工具", "API"],
        )
    ]
    assert harness.tool_results(run.started.turn_id)[0] == {
        "id": "475",
        "status": "updated",
        "note": "补充已保存，后台会重新建立检索索引",
    }
    assert "update_record" in BASE_PROMPT


async def test_update_record_requires_a_field() -> None:
    model = ScriptedChatModel(
        [Step(tool_calls=[call("u", "update_record", {"id": "475"})]), Step(text="没改")]
    )
    harness = Harness(model, records=[StoredRecord("475", "link", "链接", "x", NOW)])
    run = await harness.ask("改", await harness.new_conversation())
    result = harness.tool_results(run.started.turn_id)[0]
    assert result["error"] == "INVALID_ARGUMENT"
    assert "至少" in str(result["message"])
    assert harness.records.updated == []


async def test_update_and_cancel_reminder() -> None:
    model = ScriptedChatModel(
        [
            Step(
                tool_calls=[
                    call(
                        "c",
                        "create_reminder",
                        {"title": "开会", "fire_at": "2026-12-08T09:00:00+08:00"},
                    )
                ]
            ),
            Step(tool_calls=[call("u0", "update_reminder", {"id": "1"})]),
            Step(
                tool_calls=[
                    call(
                        "u",
                        "update_reminder",
                        {"id": "1", "fire_at": "2026-12-08T10:00:00+08:00", "rrule": None},
                    )
                ]
            ),
            Step(tool_calls=[call("x", "cancel_reminder", {"id": "1"})]),
            Step(text="好"),
        ]
    )
    harness = Harness(model)
    run = await harness.ask("改一下再取消", await harness.new_conversation())
    results = harness.tool_results(run.started.turn_id)
    assert results[1]["error"] == "INVALID_ARGUMENT"
    assert results[2]["nextFireAt"] == "2026-12-08 10:00 星期二"
    assert results[3] == {"id": "1", "title": "开会", "status": "cancelled"}
    # 取消不发 reminder 事件；同一提醒的快照只留最后一次
    assert len([e for e in run.events if isinstance(e, ReminderChanged)]) == 2
    refs = harness.store.turns[run.started.turn_id].reminder_refs
    assert len(refs) == 1
    assert refs[0].next_fire_at is not None
    assert refs[0].next_fire_at == datetime(2026, 12, 8, 2, tzinfo=UTC)


async def test_model_error_fails_turn_and_is_excluded_later() -> None:
    """用例 8：模型报错 → failed / MODEL_UNAVAILABLE；第二轮的请求里没有第一轮的任何消息。"""
    model = ScriptedChatModel(
        [
            Step(tool_calls=[call("c1", "search_records", {"query": "跑步"})]),
            ModelUnavailableError(),
            Step(text="第二轮回答"),
        ]
    )
    harness = Harness(model, records=[RUN])
    cid = await harness.new_conversation()
    first = await harness.ask("第一问", cid)
    assert first.outcome.status is TurnStatus.FAILED
    assert first.events[-1] == TurnFailed(
        code="MODEL_UNAVAILABLE", message="模型暂时不可用，请稍后重试或新建对话"
    )
    turn = harness.store.turns[first.started.turn_id]
    assert (turn.status, turn.stop_reason, turn.error_code) == (
        TurnStatus.FAILED,
        StopReason.MODEL_ERROR,
        "MODEL_UNAVAILABLE",
    )
    await harness.ask("第二问", cid)
    second_request = model.requests[-1]
    assert {m.turn_id for m in second_request.messages} == {(turn.id or 0) + 1}
    assert harness.events_log.events[-2].type == "assistant.turn.failed" or any(
        e.type == "assistant.turn.failed" for e in harness.events_log.events
    )


async def test_model_request_error_and_budget_are_internal() -> None:
    model = ScriptedChatModel([ModelRequestError("400")])
    harness = Harness(model)
    run = await harness.ask("x", await harness.new_conversation())
    assert run.events[-1] == TurnFailed(code="INTERNAL", message="服务器内部错误")
    assert harness.store.turns[run.started.turn_id].stop_reason is StopReason.INTERNAL_ERROR

    big = Usage(input_tokens=300_000, output_tokens=200_000)
    model = ScriptedChatModel(
        [Step(tool_calls=[call("c", "search_records", {"query": "x"})], usage=big)]
    )
    harness = Harness(model)
    run = await harness.ask("x", await harness.new_conversation())
    assert isinstance(run.events[-1], TurnFailed)
    assert run.events[-1].code == "INTERNAL"
    assert len(model.requests) == 1


async def test_length_and_empty_answers() -> None:
    model = ScriptedChatModel([Step(text="很长很长", finish_reason="length")])
    harness = Harness(model)
    run = await harness.ask("写一篇", await harness.new_conversation())
    assert run.events[-2:] == [
        TextChunk(LENGTH_NOTE),
        TurnDone(run.outcome.message_id, Usage(100, 0, 10)),
    ]
    assert run.outcome.stop_reason is StopReason.LENGTH
    # 提示文字只发给前端，不写进日志
    assert LENGTH_NOTE not in "".join(m.text for m in harness.store.messages.values())

    harness = Harness(ScriptedChatModel([Step(text="")]))
    run = await harness.ask("？", await harness.new_conversation())
    assert run.outcome.stop_reason is StopReason.EMPTY
    assert run.events[-2] == TextChunk(EMPTY_NOTE)


async def test_truncated_step_with_tool_calls_keeps_log_well_formed() -> None:
    model = ScriptedChatModel(
        [
            Step(tool_calls=[call("c", "search_records", {"query": "x"})], finish_reason="length"),
            Step(text="下一轮"),
        ]
    )
    harness = Harness(model)
    cid = await harness.new_conversation()
    run = await harness.ask("x", cid)
    assert run.outcome.stop_reason is StopReason.LENGTH
    assert harness.tool_results(run.started.turn_id) == [
        {"error": "TOOL_SKIPPED", "message": "回答被截断，这个工具调用没有执行"}
    ]
    assert not [e for e in run.events if isinstance(e, ToolStarted)]
    await harness.ask("继续", cid)
    roles = [m.role for m in model.requests[-1].messages]
    assert roles == [Role.USER, Role.ASSISTANT, Role.TOOL, Role.USER]


async def test_reasoning_content_is_passed_back() -> None:
    """用例 7：第二轮的请求里，第一轮助手消息的 reasoning_content 与日志逐字相同。"""
    model = ScriptedChatModel(
        [
            Step(
                reasoning="思考 A\n第二行",
                tool_calls=[call("c1", "search_records", {"query": "跑步"})],
            ),
            Step(reasoning="思考 B", text="答案 [#123]"),
            Step(text="第二轮"),
        ]
    )
    harness = Harness(model, records=[RUN])
    cid = await harness.new_conversation()
    first = await harness.ask("第一问", cid)
    await harness.ask("第二问", cid)
    logged = [m for m in harness.turn_messages(first.started.turn_id) if m.role is Role.ASSISTANT]
    sent = [m for m in model.requests[-1].messages if m.role is Role.ASSISTANT]
    assert (
        [m.reasoning_content for m in sent]
        == [m.reasoning_content for m in logged]
        == ["思考 A\n第二行", "思考 B"]
    )


async def test_history_truncation() -> None:
    """用例 14：上一轮 input_tokens 超预算后，新请求从某个完整轮次开始；之后几轮起点不变。"""
    small = Usage(input_tokens=500, output_tokens=10)
    big = Usage(input_tokens=5000, output_tokens=10)
    long_answer = "很长的回答" * 200  # 1000 字 ≈ 750 token
    model = ScriptedChatModel(
        [
            Step(text=long_answer, usage=small),
            Step(text=long_answer, usage=small),
            Step(text=long_answer, usage=big),
            Step(text="第四轮", usage=small),
            Step(text="第五轮", usage=small),
        ]
    )
    harness = Harness(model, history_budget_tokens=2000)
    cid = await harness.new_conversation()
    runs = [await harness.ask(f"第{i}问", cid) for i in range(1, 6)]
    # 第 4 轮开始时截断：保留不超过 1000 token 的最近完整轮次（第 3 轮）
    fourth = model.requests[3]
    assert {m.turn_id for m in fourth.messages} == {
        runs[2].started.turn_id,
        runs[3].started.turn_id,
    }
    assert harness.store.conversations[cid].context_start_turn_id == runs[2].started.turn_id
    started = [e for e in harness.events_log.events if e.type == "assistant.turn.started"]
    assert started[3].data["truncatedFrom"] is None
    assert started[3].data["contextStart"] == str(runs[2].started.turn_id)
    # 第 5 轮起点不变
    fifth = model.requests[4]
    assert min(m.turn_id for m in fifth.messages) == runs[2].started.turn_id
    assert "truncatedFrom" not in started[4].data


async def test_title_generated_after_first_completed_turn() -> None:
    """用例 17：第一轮后先有草稿标题，后台生成后变为 auto；用户改过的标题不被覆盖。"""
    harness = Harness(ScriptedChatModel([Step(text="你上周跑了 3 次"), Step(text="第二轮")]))
    cid = await harness.new_conversation()
    await harness.ask("我上周跑了几次步？", cid)
    draft = harness.store.conversations[cid]
    assert (draft.title, draft.title_source) == ("我上周跑了几次步？", TitleSource.DRAFT)
    await harness.background.drain()
    conversation = harness.store.conversations[cid]
    assert (conversation.title, conversation.title_source) == ("跑步次数", TitleSource.AUTO)
    assert harness.titles.calls == [(cid, "我上周跑了几次步？", "你上周跑了 3 次")]
    await harness.ask("再问", cid)
    await harness.background.drain()
    assert len(harness.titles.calls) == 1

    harness = Harness(ScriptedChatModel([Step(text="答")]))
    cid = await harness.new_conversation()
    harness.store.conversations[cid].rename("我起的名字", NOW)
    await harness.ask("问题", cid)
    await harness.background.drain()
    assert harness.store.conversations[cid].title == "我起的名字"
    assert harness.titles.calls == []


async def test_title_failure_keeps_draft() -> None:
    harness = Harness(ScriptedChatModel([Step(text="答")]))
    harness.titles.fail = True
    cid = await harness.new_conversation()
    await harness.ask("我的问题是什么", cid)
    await harness.background.drain()
    conversation = harness.store.conversations[cid]
    assert (conversation.title, conversation.title_source) == ("我的问题是什么", TitleSource.DRAFT)


async def test_supervisor_cancel_and_disconnect() -> None:
    """停止：轮次标为 cancelled、最后一条事件是 TURN_CANCELLED；客户端断开（用例 12）后本轮继续跑完。"""
    model = ScriptedChatModel([Step(text="慢慢想", delay=10), Step(text="答案", delay=0.05)])
    harness = Harness(model)
    supervisor = TurnSupervisor(harness.run_turn, harness.uow, harness.clock)
    cid = await harness.new_conversation()
    started = await harness.start_turn(StartTurnCommand(cid, "第一问"))
    subscription = supervisor.launch(started)
    await asyncio.sleep(0.01)
    cancelled = await CancelTurn(harness.uow, supervisor, harness.clock)(cid, started.turn_id)
    assert cancelled.status is TurnStatus.CANCELLED
    event = await asyncio.wait_for(subscription.get(), 1)
    assert event == TurnFailed(code="TURN_CANCELLED", message="已停止生成")
    assert any(e.type == "assistant.turn.cancelled" for e in harness.events_log.events)
    # 停止后可以立刻发下一条；订阅者断开后本轮照样跑完
    second = await harness.start_turn(StartTurnCommand(cid, "第二问"))
    subscription = supervisor.launch(second)
    subscription.close()
    await supervisor.wait(second.turn_id)
    turn = harness.store.turns[second.turn_id]
    assert turn.status is TurnStatus.COMPLETED
    assert [m.role for m in harness.turn_messages(second.turn_id)] == [Role.USER, Role.ASSISTANT]
    # 被停止的那一轮不进入上下文
    assert {m.turn_id for m in model.requests[-1].messages} == {second.turn_id}
    # 已经结束的轮次再「停止」：返回原状态
    again = await CancelTurn(harness.uow, supervisor, harness.clock)(cid, second.turn_id)
    assert again.status is TurnStatus.COMPLETED


async def test_run_turn_control_cancel_directly() -> None:
    harness = Harness(ScriptedChatModel([Step(text="慢", delay=10)]))
    control = TurnControl()
    cid = await harness.new_conversation()
    task = asyncio.create_task(harness.ask("问", cid, control))
    await asyncio.sleep(0.01)
    control.cancel_requested = True
    task.cancel()
    run = await task
    assert run.outcome.status is TurnStatus.CANCELLED
    assert harness.store.turns[run.started.turn_id].status is TurnStatus.CANCELLED
