import { LUNAR_FIRST_NEW_YEAR, LUNAR_YEARS } from './lunar-data';

/*
 * 公历 → 农历（农历 1900–2100 年），数据由后端同一份数据生成，换算结果与后端一致。
 * 不用浏览器的 Intl 农历：它在一些年份差一天（如把 2027 年正月初一算成腊月三十）。
 */

export interface LunarDate {
  /** 1–12 */
  month: number;
  /** 是否闰月 */
  leap: boolean;
  /** 1–30 */
  day: number;
}

interface LunarMonth {
  month: number;
  leap: boolean;
  days: number;
}

const DAY_MS = 24 * 60 * 60 * 1000;
const LEAP_BIG_BIT = 1 << 12;
const LEAP_MONTH_SHIFT = 13;
const LEAP_MONTH_MASK = 0xf;
const MONTH_NAMES: readonly string[] = [
  '正月',
  '二月',
  '三月',
  '四月',
  '五月',
  '六月',
  '七月',
  '八月',
  '九月',
  '十月',
  '十一月',
  '腊月',
];
const DIGITS = '一二三四五六七八九十';

function monthDays(big: boolean): number {
  return big ? 30 : 29;
}

/** 某个农历年的各月（闰月排在同号的月份后面） */
function monthsOf(info: number): LunarMonth[] {
  const leapMonth = (info >> LEAP_MONTH_SHIFT) & LEAP_MONTH_MASK;
  const months: LunarMonth[] = [];
  for (let month = 1; month <= 12; month += 1) {
    months.push({ month, leap: false, days: monthDays((info & (1 << (month - 1))) !== 0) });
    if (month === leapMonth) {
      months.push({ month, leap: true, days: monthDays((info & LEAP_BIG_BIT) !== 0) });
    }
  }
  return months;
}

/** 公历日期（年、月 1–12、日）→ 农历；超出数据范围时返回 undefined。 */
export function toLunar(year: number, month: number, day: number): LunarDate | undefined {
  const first = Date.UTC(
    LUNAR_FIRST_NEW_YEAR.year,
    LUNAR_FIRST_NEW_YEAR.month - 1,
    LUNAR_FIRST_NEW_YEAR.day,
  );
  let offset = Math.round((Date.UTC(year, month - 1, day) - first) / DAY_MS);
  if (offset < 0) return undefined;
  for (const info of LUNAR_YEARS) {
    for (const lunarMonth of monthsOf(info)) {
      if (offset < lunarMonth.days) {
        return { month: lunarMonth.month, leap: lunarMonth.leap, day: offset + 1 };
      }
      offset -= lunarMonth.days;
    }
  }
  return undefined;
}

/** 3 →「三月」、12 →「腊月」、闰 6 →「闰六月」（与后端的写法一致） */
export function lunarMonthName(month: number, leap: boolean): string {
  return `${leap ? '闰' : ''}${MONTH_NAMES[month - 1] ?? ''}`;
}

/** 1 →「初一」、20 →「二十」、29 →「廿九」 */
export function lunarDayName(day: number): string {
  if (day <= 10) return `初${DIGITS[day - 1] ?? ''}`;
  if (day < 20) return `十${DIGITS[day - 11] ?? ''}`;
  if (day === 20) return '二十';
  if (day < 30) return `廿${DIGITS[day - 21] ?? ''}`;
  return '三十';
}
