"""生成前端的农历数据表 ``frontend/src/features/reminders/lib/lunar-data.ts``。

前端编辑提醒时要把公历日期换算成农历（「每年农历三月廿九」）。浏览器自带的 ``Intl`` 农历在一些年份
差一天（如 2027 年春节算成 2 月 5 日），所以用后端同一份数据（borax）生成数据表，前后端结果一致。

用法（在 ``backend/`` 下）：``uv run python scripts/gen_lunar_table.py``，然后在 ``frontend/`` 下 ``pnpm format``。
"""

from pathlib import Path

from borax.calendars.lunardate import LCalendars, LunarDate

FIRST_YEAR = 1900
LAST_YEAR = 2100
BIG_MONTH = 30
OUTPUT = Path(__file__).resolve().parents[2] / "frontend/src/features/reminders/lib/lunar-data.ts"


def encode(year: int) -> int:
    """一个农历年：第 0–11 位为 1–12 月是否大月，第 12 位为闰月是否大月，第 13–16 位为闰几月。"""
    value = 0
    for month in range(1, 13):
        if LCalendars.ndays(year, month, 0) == BIG_MONTH:
            value |= 1 << (month - 1)
    leap = LCalendars.leap_month(year)
    if leap:
        if LCalendars.ndays(year, leap, 1) == BIG_MONTH:
            value |= 1 << 12
        value |= leap << 13
    return value


def main() -> None:
    """写出数据表。"""
    first = LunarDate(FIRST_YEAR, 1, 1).to_solar_date()
    values = ", ".join(f"0x{encode(y):05x}" for y in range(FIRST_YEAR, LAST_YEAR + 1))
    OUTPUT.write_text(
        "// 由 backend/scripts/gen_lunar_table.py 根据 borax 生成，不要手改。\n"
        "\n"
        f"/** 数据表的第一个农历年 */\n"
        f"export const LUNAR_FIRST_YEAR = {FIRST_YEAR};\n"
        "\n"
        f"/** 农历 {FIRST_YEAR} 年正月初一（公历） */\n"
        f"export const LUNAR_FIRST_NEW_YEAR = {{ year: {first.year}, month: {first.month}, "
        f"day: {first.day} }};\n"
        "\n"
        f"/**\n"
        f" * 农历 {FIRST_YEAR}–{LAST_YEAR} 年，每年一个数：第 0–11 位为 1–12 月是否大月（30 天），\n"
        " * 第 12 位为闰月是否大月，第 13–16 位为闰几月（0 表示没有闰月）。\n"
        " */\n"
        f"export const LUNAR_YEARS: readonly number[] = [{values}];\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
