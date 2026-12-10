"""搜索词里的个人信息：号码规则、``PrivacyGuardHook`` + 循环里的确认流程（允许、不允许、超时）、
后台轮次的确认通道（``TurnSupervisor``、``ResolveApproval``）、SSE 编码。"""

import asyncio
import json

import pytest

from cicada.assistant.adapters.api.sse import encode_event
from cicada.assistant.app.conversations import GetConversation
from cicada.assistant.app.hooks.privacy import CHECK_FAILED_NOTE, DENIED_HINT, QUESTION
from cicada.assistant.app.kernel.approvals import (
    ApprovalGate,
    ApprovalOutcome,
    ApprovalRequest,
)
from cicada.assistant.app.kernel.context import LoopSettings
from cicada.assistant.app.kernel.events import (
    AgentEvent,
    ApprovalRequested,
    ApprovalResolved,
    TurnDone,
)
from cicada.assistant.app.resolve_approval import ResolveApproval
from cicada.assistant.app.run_turn import TurnControl
from cicada.assistant.app.start_turn import StartTurnCommand
from cicada.assistant.app.supervisor import TurnSupervisor
from cicada.assistant.domain.errors import ApprovalNotFoundError
from cicada.assistant.domain.model import Role
from cicada.assistant.domain.privacy import SensitiveItem, find_personal_numbers
from tests.assistant.fakes import Harness, Step, TurnRun
from tests.assistant.test_web_search import FakeJudge, FakeWebSearch, harness_with_search, web

PHONE_QUERY = "13812345678 归属地"


# ---------------------------------------------------------------- 号码规则


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("13812345678 归属地", [("13812345678", "手机号")]),
        (
            "联系 138-1234-5678 或 +86 139 1234 5678",
            [
                ("138-1234-5678", "手机号"),
                ("+86 139 1234 5678", "手机号"),
            ],
        ),
        ("身份证 11010519491231002X 查询", [("11010519491231002X", "身份证号")]),
        ("卡号 6222 0202 0000 0000 006 余额", [("6222 0202 0000 0000 006", "银行卡号")]),
        ("发到 zhang.wei@example.com", [("zhang.wei@example.com", "邮箱")]),
        ("皖A12345 违章", [("皖A12345", "车牌号")]),
        ("新能源 粤B·D12345 年检", [("粤B·D12345", "车牌号")]),
    ],
)
def test_numbers_found(text: str, expected: list[tuple[str, str]]) -> None:
    assert [(i.text, i.kind) for i in find_personal_numbers(text)] == expected


@pytest.mark.parametrize(
    "text",
    [
        "合肥 天气 2026-12-10",
        "合肥 12月10日 3～12℃ 东北风 2 级",
        "身份证 110105194912310021 查询",  # 校验码不对
        "订单 1234 5678 1234 5678",  # 不满足 Luhn
        "iPhone 17 Pro 价格",
        "高铁 G1234 时刻表",
    ],
)
def test_ordinary_text_has_no_numbers(text: str) -> None:
    assert find_personal_numbers(text) == []


# ---------------------------------------------------------------- 钩子 + 循环


async def run_with_answer(
    harness: Harness, text: str, answer: bool | None
) -> tuple[TurnRun, list[str]]:
    """跑一轮；等到出现确认时按 answer 回应（None 表示不回应，等它超时）。"""
    control = TurnControl()
    cid = await harness.new_conversation()
    task = asyncio.create_task(harness.ask(text, cid, control))
    asked: list[str] = []
    while not task.done():
        pending = control.approvals.pending()
        if pending and answer is not None:
            asked.append(pending[0].call_id)
            assert control.approvals.resolve(pending[0].call_id, answer)
        await asyncio.sleep(0.001)
    return await task, asked


async def test_query_without_personal_info_is_not_asked() -> None:
    search = FakeWebSearch()
    judge = FakeJudge()
    harness = harness_with_search([web("w1"), Step(text="多云")], search, judge=judge)
    run, asked = await run_with_answer(harness, "合肥天气", answer=True)
    assert asked == []
    assert not any(isinstance(e, ApprovalRequested) for e in run.events)
    assert judge.calls == ["合肥 今天 天气"]
    assert len(search.queries) == 1


async def test_allowed_after_confirmation() -> None:
    search = FakeWebSearch()
    harness = harness_with_search([web("w1", PHONE_QUERY), Step(text="是合肥的号码")], search)
    run, asked = await run_with_answer(harness, "我记的那个号码是哪里的", answer=True)
    assert asked == ["w1"]
    requested = next(e for e in run.events if isinstance(e, ApprovalRequested))
    assert requested.request == ApprovalRequest(
        question=QUESTION,
        content=PHONE_QUERY,
        items=(SensitiveItem("13812345678", "手机号"),),
    )
    assert requested.timeout_s == 300.0
    assert ApprovalResolved("w1", ApprovalOutcome.ALLOWED) in run.events
    assert [q for q, _ in search.queries] == [PHONE_QUERY]
    tool = next(m for m in harness.turn_messages(run.started.turn_id) if m.role is Role.TOOL)
    assert tool.meta["approval"] == "allowed"
    assert json.loads(tool.text)["count"] == 1


async def test_denied_is_returned_to_model() -> None:
    search = FakeWebSearch()
    harness = harness_with_search([web("w1", PHONE_QUERY), Step(text="好的，不搜了")], search)
    run, _ = await run_with_answer(harness, "我记的那个号码是哪里的", answer=False)
    assert search.queries == []
    assert harness.tool_results(run.started.turn_id) == [
        {"error": "USER_DENIED", "message": f"用户没有同意这次操作。{DENIED_HINT}"}
    ]
    assert isinstance(run.events[-1], TurnDone)


async def test_no_answer_expires() -> None:
    search = FakeWebSearch()
    harness = harness_with_search(
        [web("w1", PHONE_QUERY), Step(text="没等到确认")],
        search,
        settings=LoopSettings(approval_timeout_s=0.05),
    )
    run, _ = await run_with_answer(harness, "我记的那个号码是哪里的", answer=None)
    assert search.queries == []
    [result] = harness.tool_results(run.started.turn_id)
    assert result["error"] == "APPROVAL_EXPIRED"
    assert ApprovalResolved("w1", ApprovalOutcome.EXPIRED) in run.events


async def test_info_the_user_typed_is_not_asked() -> None:
    search = FakeWebSearch()
    harness = harness_with_search([web("w1", PHONE_QUERY), Step(text="合肥")], search)
    _, asked = await run_with_answer(harness, "查一下 13812345678 是哪里的号码", answer=True)
    assert asked == []
    assert len(search.queries) == 1


async def test_model_found_items_and_failed_check() -> None:
    judge = FakeJudge(
        items=[SensitiveItem("张伟", "姓名+病情"), SensitiveItem("糖尿病", "姓名+病情")]
    )
    harness = harness_with_search(
        [web("w1", "张伟 糖尿病 用药"), Step(text="好")], FakeWebSearch(), judge=judge
    )
    run, asked = await run_with_answer(harness, "我爸最近用的药有什么注意的", answer=True)
    requested = next(e for e in run.events if isinstance(e, ApprovalRequested))
    assert [i.text for i in requested.request.items] == ["张伟", "糖尿病"]
    assert asked == ["w1"]

    failing = harness_with_search(
        [web("w1"), Step(text="好")], FakeWebSearch(), judge=FakeJudge(fail=True)
    )
    run, asked = await run_with_answer(failing, "合肥天气", answer=True)
    requested = next(e for e in run.events if isinstance(e, ApprovalRequested))
    assert (requested.request.items, requested.request.note) == ((), CHECK_FAILED_NOTE)
    assert asked == ["w1"]


async def test_without_gate_ask_is_denied() -> None:
    """没有确认通道的轮次（例如测试里直接跑循环）按拒绝处理。"""
    search = FakeWebSearch()
    harness = harness_with_search([web("w1", PHONE_QUERY), Step(text="好")], search)
    cid = await harness.new_conversation()
    started = await harness.start_turn(StartTurnCommand(cid, "号码是哪里的"))
    events: list[AgentEvent] = []
    control = TurnControl()
    control.approvals = None  # type: ignore[assignment]  模拟没有确认通道
    await harness.run_turn(started, events.append, control)
    [result] = harness.tool_results(started.turn_id)
    assert result["error"] == "PERMISSION_DENIED"
    assert search.queries == []


# ---------------------------------------------------------------- 后台轮次


async def test_supervisor_pending_and_resolve_through_use_case() -> None:
    search = FakeWebSearch()
    harness = harness_with_search([web("w1", PHONE_QUERY), Step(text="是合肥的")], search)
    supervisor = TurnSupervisor(harness.run_turn, harness.uow, harness.clock)
    cid = await harness.new_conversation()
    started = await harness.start_turn(StartTurnCommand(cid, "我记的那个号码是哪里的"))
    subscription = supervisor.launch(started)
    while not isinstance(await subscription.get(), ApprovalRequested):
        pass
    [pending] = supervisor.pending_approvals(started.turn_id)
    assert (pending.call_id, pending.tool) == ("w1", "web_search")

    detail = await GetConversation(harness.uow, approvals=supervisor)(cid)
    assert [a.call_id for a in detail.turns[-1].pending_approvals] == ["w1"]

    resolve = ResolveApproval(supervisor)
    with pytest.raises(ApprovalNotFoundError):
        resolve(cid + 1, started.turn_id, "w1", True)  # 会话不对
    with pytest.raises(ApprovalNotFoundError):
        resolve(cid, started.turn_id, "nope", True)
    assert resolve(cid, started.turn_id, "w1", True) is ApprovalOutcome.ALLOWED
    with pytest.raises(ApprovalNotFoundError):
        resolve(cid, started.turn_id, "w1", False)  # 已经处理过
    await supervisor.wait(started.turn_id)
    assert [q for q, _ in search.queries] == [PHONE_QUERY]
    assert supervisor.pending_approvals(started.turn_id) == []


async def test_gate_ignores_unknown_and_late_answers() -> None:
    gate = ApprovalGate()
    request = ApprovalRequest(question="?", content="x")
    assert gate.resolve("c1", True) is False
    gate.open("c1", "web_search", request, 0.01)
    assert [a.call_id for a in gate.pending()] == ["c1"]
    outcome = await gate.wait("c1")
    assert outcome is ApprovalOutcome.EXPIRED
    assert gate.resolve("c1", True) is False
    assert gate.pending() == []


def test_sse_encoding() -> None:
    request = ApprovalRequest(
        question=QUESTION, content=PHONE_QUERY, items=(SensitiveItem("13812345678", "手机号"),)
    )
    raw = encode_event(ApprovalRequested("w1", "web_search", request, 300.0)).decode()
    assert raw.startswith("event: approval\n")
    data = json.loads(raw.split("data: ", 1)[1])
    assert data == {
        "callId": "w1",
        "name": "web_search",
        "question": QUESTION,
        "content": PHONE_QUERY,
        "items": [{"text": "13812345678", "kind": "手机号"}],
        "note": "",
        "timeoutSeconds": 300,
    }
    end = encode_event(ApprovalResolved("w1", ApprovalOutcome.DENIED)).decode()
    assert end.startswith("event: approval_end\n")
    assert json.loads(end.split("data: ", 1)[1]) == {"callId": "w1", "outcome": "denied"}
