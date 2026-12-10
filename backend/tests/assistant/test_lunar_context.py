"""问答上下文里的「今天农历」：borax 适配器的叫法，以及 clock 提供者按用户时区取今天。"""

from datetime import date, timedelta

from cicada.assistant.adapters.lunar import BoraxLunarCalendar
from cicada.assistant.app.kernel.prompt import PromptInput, render_user_message
from cicada.assistant.app.prompts import ClockProvider
from tests.assistant.fakes import NOW


async def test_borax_names() -> None:
    calendar = BoraxLunarCalendar()
    assert await calendar.describe(date(2026, 12, 10)) == "十一月初二"
    assert await calendar.describe(date(2027, 2, 5)) == "腊月廿九（除夕）"
    assert await calendar.describe(date(2030, 2, 2)) == "腊月三十（除夕）"
    assert await calendar.describe(date(2025, 7, 25)) == "闰六月初一"
    assert await calendar.describe(date(2027, 2, 6)) == "正月初一"
    assert await calendar.describe(date(1800, 1, 1)) is None


class RecordingCalendar:
    def __init__(self, answer: str | None) -> None:
        self.answer = answer
        self.days: list[date] = []

    async def describe(self, day: date) -> str | None:
        self.days.append(day)
        return self.answer


async def test_clock_adds_lunar_line_for_local_today() -> None:
    calendar = RecordingCalendar("十一月初二")
    late = NOW + timedelta(hours=3)  # UTC 16:05：上海已经是 12 月 8 日，纽约还是 7 日
    shanghai = PromptInput(conversation_id=1, now=late, timezone="Asia/Shanghai", user_text="a")
    message = await render_user_message([ClockProvider(calendar)], shanghai)
    assert "今天农历：十一月初二\n</context>" in message
    new_york = PromptInput(conversation_id=1, now=late, timezone="America/New_York", user_text="a")
    await render_user_message([ClockProvider(calendar)], new_york)
    assert calendar.days == [date(2026, 12, 8), date(2026, 12, 7)]


async def test_clock_without_lunar_answer_has_two_lines() -> None:
    prompt = PromptInput(conversation_id=1, now=NOW, timezone="Asia/Shanghai", user_text="a")
    message = await render_user_message([ClockProvider(RecordingCalendar(None))], prompt)
    assert "农历" not in message
