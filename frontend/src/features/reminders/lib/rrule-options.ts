import { zonedWeekdayAndDay } from '../../../shared/lib/format-date';
import type { RepeatOption } from '../model';

/*
 * 「重复」选项与 RRULE 的互相转换。「当天」指提醒时间在提醒时区里的星期几 / 几号。
 * 无法识别的 RRULE 归为「自定义」，原样保留，交给后端校验。
 */

const WEEKDAY_CODES: readonly string[] = ['SU', 'MO', 'TU', 'WE', 'TH', 'FR', 'SA'];
const WEEKDAY_LABELS: readonly string[] = ['日', '一', '二', '三', '四', '五', '六'];
const WORKDAYS = 'FR,MO,TH,TU,WE';
/** 不影响判断的键 */
const IGNORED_KEYS = new Set(['WKST']);

export function normalizeRrule(rrule: string): string {
  return rrule.trim().replace(/^RRULE:/i, '');
}

function parseRrule(rrule: string): Map<string, string> {
  const parts = new Map<string, string>();
  for (const segment of normalizeRrule(rrule).split(';')) {
    const [key, value] = segment.split('=');
    if (key === undefined || value === undefined || key.trim() === '') continue;
    const name = key.trim().toUpperCase();
    if (IGNORED_KEYS.has(name)) continue;
    if (name === 'INTERVAL' && value.trim() === '1') continue;
    parts.set(name, value.trim().toUpperCase());
  }
  return parts;
}

function onlyKeys(parts: Map<string, string>, keys: readonly string[]): boolean {
  return parts.size === keys.length && keys.every((key) => parts.has(key));
}

/** RRULE → 「重复」选项 */
export function rruleToRepeat(
  rrule: string | undefined,
  date: Date,
  timeZone: string,
): RepeatOption {
  if (rrule === undefined || normalizeRrule(rrule) === '') return 'none';
  const parts = parseRrule(rrule);
  const freq = parts.get('FREQ');
  const { weekday, monthDay } = zonedWeekdayAndDay(date, timeZone);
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
  return 'custom';
}

/** 「重复」选项 → RRULE；不重复时返回 undefined */
export function repeatToRrule(
  option: RepeatOption,
  date: Date,
  timeZone: string,
  customRrule = '',
): string | undefined {
  const { weekday, monthDay } = zonedWeekdayAndDay(date, timeZone);
  if (option === 'none') return undefined;
  if (option === 'daily') return 'FREQ=DAILY';
  if (option === 'weekdays') return 'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR';
  if (option === 'weekly') return `FREQ=WEEKLY;BYDAY=${WEEKDAY_CODES[weekday] ?? 'MO'}`;
  if (option === 'monthly') return `FREQ=MONTHLY;BYMONTHDAY=${monthDay}`;
  const value = normalizeRrule(customRrule);
  return value === '' ? undefined : value;
}

/** 「重复」选项的中文描述；date 未知（时间还没填好）时不写具体星期几 / 几号 */
export function describeRepeat(
  option: RepeatOption,
  date: Date | undefined,
  timeZone: string,
): string {
  const day = date === undefined ? undefined : zonedWeekdayAndDay(date, timeZone);
  if (option === 'none') return '不重复';
  if (option === 'daily') return '每天';
  if (option === 'weekdays') return '工作日';
  if (option === 'weekly') {
    return day === undefined ? '每周' : `每周${WEEKDAY_LABELS[day.weekday] ?? ''}`;
  }
  if (option === 'monthly') return day === undefined ? '每月' : `每月 ${day.monthDay} 日`;
  return '自定义';
}

/** RRULE 的中文描述；认不出来的显示规则原文 */
export function describeRrule(rrule: string, date: Date, timeZone: string): string {
  const option = rruleToRepeat(rrule, date, timeZone);
  return option === 'custom'
    ? `自定义（${normalizeRrule(rrule)}）`
    : describeRepeat(option, date, timeZone);
}
