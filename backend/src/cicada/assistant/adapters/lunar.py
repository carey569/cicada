"""``LunarCalendar`` 的 borax 实现（查表，覆盖农历 1900–2100 年）。"""

from datetime import date

from borax.calendars.lunardate import LCalendars, LunarDate

_MONTHS = (
    "正月",
    "二月",
    "三月",
    "四月",
    "五月",
    "六月",
    "七月",
    "八月",
    "九月",
    "十月",
    "十一月",
    "腊月",
)


class BoraxLunarCalendar:
    """公历日期 → 「十一月初二」这样的农历叫法；腊月最后一天注明「除夕」。"""

    async def describe(self, day: date) -> str | None:
        """超出 borax 支持的范围时返回 None。"""
        try:
            lunar = LunarDate.from_solar(day)
            days = LCalendars.ndays(lunar.year, lunar.month, lunar.leap)
        except ValueError:  # 超出 1900–2100（borax 的 InvalidLunarDateError 也是 ValueError）
            return None
        text = f"{'闰' if lunar.leap else ''}{_MONTHS[lunar.month - 1]}{lunar.cn_day}"
        if lunar.month == 12 and not lunar.leap and lunar.day == days:
            text += "（除夕）"
        return str(text)
