"""领域规则：轮次状态流转、会话标题、历史截断、消息校验、提示片段稳定。"""

from datetime import timedelta

import pytest

from cicada.assistant.app.kernel.prompt import (
    PromptInput,
    render_system_prompt,
    render_user_message,
)
from cicada.assistant.app.prompts import BASE_PROMPT, BaseFragment, ClockProvider
from cicada.assistant.domain.errors import InvalidMessageError, TurnNotRunningError
from cicada.assistant.domain.history import TurnSize, estimate_tokens, plan_truncation
from cicada.assistant.domain.model import (
    Conversation,
    StopReason,
    TitleSource,
    Turn,
    TurnStatus,
    Usage,
    validate_message_text,
)
from tests.assistant.fakes import BINDING, NOW


def new_turn() -> Turn:
    turn = Turn.start(1, system_prompt="s", tools_digest="d", idempotency_key=None, now=NOW)
    turn.id = 7
    return turn


def test_turn_advances_and_completes() -> None:
    turn = new_turn()
    assert turn.advance() == 1
    assert turn.advance() == 2
    turn.record_step(Usage(input_tokens=100, output_tokens=5))
    turn.record_step(Usage(input_tokens=150, cache_hit_tokens=90, output_tokens=7))
    assert turn.usage == Usage(input_tokens=250, cache_hit_tokens=90, output_tokens=12)
    assert turn.last_input_tokens == 150
    turn.complete(StopReason.FINAL, NOW)
    assert turn.status is TurnStatus.COMPLETED
    assert turn.finished_at == NOW
    with pytest.raises(TurnNotRunningError):
        turn.advance()
    with pytest.raises(TurnNotRunningError):
        turn.fail(StopReason.MODEL_ERROR, "MODEL_UNAVAILABLE", "x", NOW)
    assert not turn.cancel(NOW)


def test_turn_cancel_and_fail() -> None:
    turn = new_turn()
    assert turn.cancel(NOW)
    assert turn.status is TurnStatus.CANCELLED
    assert turn.stop_reason is StopReason.CANCELLED
    assert turn.error_code == "TURN_CANCELLED"
    other = new_turn()
    other.fail(StopReason.MODEL_ERROR, "MODEL_UNAVAILABLE", "模型不可用", NOW)
    assert (other.status, other.error_code) == (TurnStatus.FAILED, "MODEL_UNAVAILABLE")


def test_turn_is_stale() -> None:
    turn = new_turn()
    assert not turn.is_stale(NOW + timedelta(minutes=1), timedelta(minutes=2))
    assert turn.is_stale(NOW + timedelta(minutes=3), timedelta(minutes=2))
    turn.complete(StopReason.FINAL, NOW)
    assert not turn.is_stale(NOW + timedelta(minutes=3), timedelta(minutes=2))


def test_conversation_titles() -> None:
    conversation = Conversation.new(BINDING, NOW)
    conversation.start_turn("我上周跑了几次步？顺便看看配速有没有提高，还有心率的变化", NOW)
    assert conversation.title_source is TitleSource.DRAFT
    assert conversation.title == "我上周跑了几次步？顺便看看配速有没有提高，"[:20]
    assert conversation.last_turn_at == NOW
    conversation.start_turn("第二个问题", NOW)
    assert conversation.title_source is TitleSource.DRAFT
    assert conversation.apply_auto_title("  跑步次数 ", NOW)
    assert (conversation.title, conversation.title_source) == ("跑步次数", TitleSource.AUTO)
    assert not conversation.apply_auto_title("另一个", NOW)
    conversation.rename("我的跑步", NOW)
    assert not conversation.apply_auto_title("自动", NOW)
    assert conversation.title == "我的跑步"


def test_message_text_validation() -> None:
    assert validate_message_text("  你好 ") == "你好"
    with pytest.raises(InvalidMessageError):
        validate_message_text("   ")
    with pytest.raises(InvalidMessageError):
        validate_message_text("长" * 8001)


def test_plan_truncation() -> None:
    sizes = [TurnSize(1, 40_000), TurnSize(2, 20_000), TurnSize(3, 10_000), TurnSize(4, 8_000)]
    # 没超预算：不截断
    assert (
        plan_truncation(last_input_tokens=60_000, budget_tokens=64_000, turns=sizes, new_turn_id=5)
        is None
    )
    # 超预算：保留部分 ≤ 32k token（≈ 42.6k 字）：第 4、3、2 轮共 38k 字 ≈ 28.5k token
    assert (
        plan_truncation(last_input_tokens=70_000, budget_tokens=64_000, turns=sizes, new_turn_id=5)
        == 2
    )
    # 一轮都放不下：起点就是新的一轮
    big = [TurnSize(1, 100_000)]
    assert (
        plan_truncation(last_input_tokens=70_000, budget_tokens=64_000, turns=big, new_turn_id=2)
        == 2
    )
    assert estimate_tokens(4) == 3


async def test_system_prompt_is_byte_stable_within_a_day() -> None:
    """§11 用例 18：同一天两次渲染系统提示，字节完全相同；注入块带时间和时区。"""
    fragments = [BaseFragment()]
    first = PromptInput(conversation_id=1, now=NOW, timezone="Asia/Shanghai", user_text="a")
    later = PromptInput(
        conversation_id=2,
        now=NOW + timedelta(hours=1, minutes=3),
        timezone="Asia/Shanghai",
        user_text="b",
    )
    one = await render_system_prompt(fragments, first)
    two = await render_system_prompt(fragments, later)
    assert one.encode() == two.encode() == BASE_PROMPT.encode()
    assert "提醒默认上午 9:00" in one
    message = await render_user_message([ClockProvider()], first)
    assert message == (
        "<context>\n当前时间：2026-12-07 21:05 星期一\n时区：Asia/Shanghai（UTC+08:00）\n</context>\n\na"
    )
    new_york = PromptInput(conversation_id=1, now=NOW, timezone="America/New_York", user_text="x")
    assert "时区：America/New_York（UTC-05:00）" in await render_user_message(
        [ClockProvider()], new_york
    )
