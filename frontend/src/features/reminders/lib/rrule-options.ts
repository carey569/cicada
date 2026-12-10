import { zonedDateParts } from '../../../shared/lib/format-date';
import type { RepeatOption } from '../model';
import { lunarDayName, lunarMonthName, toLunar, type LunarDate } from './lunar';

/*
 * 「重复」选项与 RRULE 的互相转换。「当天」指提醒时间在提醒时区里的星期几 / 几号 / 农历日期。
 * 农历用 RFC 7529 的 RSCALE=CHINESE（闰月写作 4L），与后端一致。
 * 无法识别的 RRULE 归为「自定义」，原样保留，交给后端校验。
 */

const WEEKDAY_CODES: readonly string[] = ['SU', 'MO', 'TU', 'WE', 'TH', 'FR', 'SA'];
const WEEKDAY_LABELS: readonly string[] = ['日', '一', '二', '三', '四', '五', '六'];
const WORKDAYS = 'FR,MO,TH,TU,WE';
const LUNAR_SCALE = 'CHINESE';
/** 不影响判断的键 */
const IGNORED_KEYS = new Set(['WKST']);
/** 取默认值时不影响判断的键值 */
const DEFAULT_VALUES: ReadonlyMap<string, string> = new Map([
  ['INTERVAL', '1'],
  ['SKIP', 'BACKWARD'],
  ['BYSECOND', '0'],
]);

export function normalizeRrule(rrule: string): string {
  return rrule.trim().replace(/^RRULE:/i, '');
}

function parseRrule(rrule: string): Map<string, string> {
  const parts = new Map<string, string>();
  for (const segment of normalizeRrule(rrule).split(';')) {
    const [key, value] = segment.split('=');
    if (key === undefined || value === undefined || key.trim() === '') continue;
    const name = key.trim().toUpperCase();
    const normalized = value.trim().toUpperCase();
    if (IGNORED_KEYS.has(name) || DEFAULT_VALUES.get(name) === normalized) continue;
    parts.set(name, normalized);
  }
  return parts;
}

/** 写死的钟点（如 BYHOUR=8;BYMINUTE=0）和提醒时间的钟点相同时不影响含义，去掉后再判断 */
function dropSameClock(parts: Map<string, string>, hour: number, minute: number): void {
  for (const [key, value] of [
    ['BYHOUR', hour],
    ['BYMINUTE', minute],
  ] as const) {
    const given = parts.get(key);
    if (given !== undefined && /^\d+$/.test(given) && Number(given) === value) parts.delete(key);
  }
}

function onlyKeys(parts: Map<string, string>, keys: readonly string[]): boolean {
  return parts.size === keys.length && keys.every((key) => parts.has(key));
}

/** 提醒时间在提醒时区里对应的农历日期；超出农历数据范围时返回 undefined。 */
export function lunarDateOf(date: Date, timeZone: string): LunarDate | undefined {
  const { year, month, monthDay } = zonedDateParts(date, timeZone);
  return toLunar(year, month, monthDay);
}

/** RRULE 里的农历月份：闰四月写作 4L */
function lunarMonthCode(lunar: LunarDate): string {
  return `${lunar.month}${lunar.leap ? 'L' : ''}`;
}

export function isLunarRepeat(option: RepeatOption): boolean {
  return option === 'lunarMonthly' || option === 'lunarYearly';
}

function lunarRuleToRepeat(parts: Map<string, string>, lunar: LunarDate | undefined): RepeatOption {
  if (lunar === undefined || parts.get('BYMONTHDAY') !== String(lunar.day)) return 'custom';
  const freq = parts.get('FREQ');
  if (freq === 'MONTHLY' && onlyKeys(parts, ['FREQ', 'RSCALE', 'BYMONTHDAY'])) {
    return 'lunarMonthly';
  }
  if (
    freq === 'YEARLY' &&
    onlyKeys(parts, ['FREQ', 'RSCALE', 'BYMONTH', 'BYMONTHDAY']) &&
    parts.get('BYMONTH') === lunarMonthCode(lunar)
  ) {
    return 'lunarYearly';
  }
  return 'custom';
}

/** RRULE → 「重复」选项 */
export function rruleToRepeat(
  rrule: string | undefined,
  date: Date,
  timeZone: string,
): RepeatOption {
  if (rrule === undefined || normalizeRrule(rrule) === '') return 'none';
  const parts = parseRrule(rrule);
  const { month, weekday, monthDay, hour, minute } = zonedDateParts(date, timeZone);
  dropSameClock(parts, hour, minute);
  const rscale = parts.get('RSCALE');
  if (rscale !== undefined) {
    return rscale === LUNAR_SCALE
      ? lunarRuleToRepeat(parts, lunarDateOf(date, timeZone))
      : 'custom';
  }
  const freq = parts.get('FREQ');
  if (freq === 'DAILY' && onlyKeys(parts, ['FREQ'])) return 'daily';
  if (freq === 'WEEKLY' && onlyKeys(parts, ['FREQ', 'BYDAY'])) {
    const days = (parts.get('BYDAY') ?? '').split(',').sort().join(',');
    if (days === WORKDAYS) return 'weekdays';
    if (days === WEEKDAY_CODES[weekday]) return 'weekly';
  }
  if (
    freq === 'MONTHLY' &&
    onlyKeys(parts, ['FREQ', 'BYMONTHDAY']) &&
    parts.get('BYMONTHDAY') === String(monthDay)
  ) {
    return 'monthly';
  }
  if (freq === 'YEARLY') {
    // 只写 FREQ=YEARLY 时按第一次的日期每年重复
    if (onlyKeys(parts, ['FREQ'])) return 'yearly';
    if (
      onlyKeys(parts, ['FREQ', 'BYMONTH', 'BYMONTHDAY']) &&
      parts.get('BYMONTH') === String(month) &&
      parts.get('BYMONTHDAY') === String(monthDay)
    ) {
      return 'yearly';
    }
  }
  return 'custom';
}

/** 「重复」选项 → RRULE；不重复（或农历日期超出范围）时返回 undefined */
export function repeatToRrule(
  option: RepeatOption,
  date: Date,
  timeZone: string,
  customRrule = '',
): string | undefined {
  const { month, weekday, monthDay } = zonedDateParts(date, timeZone);
  if (option === 'none') return undefined;
  if (option === 'daily') return 'FREQ=DAILY';
  if (option === 'weekdays') return 'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR';
  if (option === 'weekly') return `FREQ=WEEKLY;BYDAY=${WEEKDAY_CODES[weekday] ?? 'MO'}`;
  if (option === 'monthly') return `FREQ=MONTHLY;BYMONTHDAY=${monthDay}`;
  if (option === 'yearly') return `FREQ=YEARLY;BYMONTH=${month};BYMONTHDAY=${monthDay}`;
  if (isLunarRepeat(option)) {
    const lunar = lunarDateOf(date, timeZone);
    if (lunar === undefined) return undefined;
    return option === 'lunarMonthly'
      ? `FREQ=MONTHLY;RSCALE=${LUNAR_SCALE};BYMONTHDAY=${lunar.day}`
      : `FREQ=YEARLY;RSCALE=${LUNAR_SCALE};BYMONTH=${lunarMonthCode(lunar)};BYMONTHDAY=${lunar.day}`;
  }
  const value = normalizeRrule(customRrule);
  return value === '' ? undefined : value;
}

/** 「重复」选项的中文描述；date 未知（时间还没填好）时不写具体日期 */
export function describeRepeat(
  option: RepeatOption,
  date: Date | undefined,
  timeZone: string,
): string {
  const day = date === undefined ? undefined : zonedDateParts(date, timeZone);
  const lunar = date === undefined ? undefined : lunarDateOf(date, timeZone);
  if (option === 'none') return '不重复';
  if (option === 'daily') return '每天';
  if (option === 'weekdays') return '工作日';
  if (option === 'weekly') {
    return day === undefined ? '每周' : `每周${WEEKDAY_LABELS[day.weekday] ?? ''}`;
  }
  if (option === 'monthly') return day === undefined ? '每月' : `每月 ${day.monthDay} 日`;
  if (option === 'yearly') {
    return day === undefined ? '每年' : `每年 ${day.month} 月 ${day.monthDay} 日`;
  }
  if (option === 'lunarMonthly') {
    return lunar === undefined ? '每月（农历）' : `每月农历${lunarDayName(lunar.day)}`;
  }
  if (option === 'lunarYearly') {
    return lunar === undefined
      ? '每年（农历）'
      : `每年农历${lunarMonthName(lunar.month, lunar.leap)}${lunarDayName(lunar.day)}`;
  }
  return '自定义';
}

/** RRULE 的中文描述；认不出来的显示规则原文 */
export function describeRrule(rrule: string, date: Date, timeZone: string): string {
  const option = rruleToRepeat(rrule, date, timeZone);
  return option === 'custom'
    ? `自定义（${normalizeRrule(rrule)}）`
    : describeRepeat(option, date, timeZone);
}
