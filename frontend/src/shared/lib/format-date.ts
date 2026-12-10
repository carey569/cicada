import { TZDate } from '@date-fns/tz';
import { differenceInCalendarDays, format } from 'date-fns';
import { zhCN } from 'date-fns/locale';
import { getUserTimeZone } from './timezone';

/*
 * 日期格式化。所有函数都按指定时区（默认用户时区）显示，渲染时调用，不另存格式化后的数据。
 */

function inZone(date: Date, timeZone: string): TZDate {
  return new TZDate(date.getTime(), timeZone);
}

/** 两个时间在某时区下相差的日历天数（a - b）。 */
export function calendarDayDiff(a: Date, b: Date, timeZone = getUserTimeZone()): number {
  return differenceInCalendarDays(inZone(a, timeZone), inZone(b, timeZone));
}

/** 14:05 */
export function formatTime(date: Date, timeZone = getUserTimeZone()): string {
  return format(inZone(date, timeZone), 'HH:mm');
}

/** 时间线的日期分组标题：今天 / 昨天 / 12月5日 / 2025年12月5日 */
export function formatDayLabel(date: Date, now = new Date(), timeZone = getUserTimeZone()): string {
  const diff = calendarDayDiff(date, now, timeZone);
  if (diff === 0) return '今天';
  if (diff === -1) return '昨天';
  const zoned = inZone(date, timeZone);
  const sameYear = zoned.getFullYear() === inZone(now, timeZone).getFullYear();
  return format(zoned, sameYear ? 'M月d日' : 'yyyy年M月d日', { locale: zhCN });
}

/** 按天分组用的键：2026-12-07 */
export function dayKey(date: Date, timeZone = getUserTimeZone()): string {
  return format(inZone(date, timeZone), 'yyyy-MM-dd');
}

/** 提醒等「将来时间」的简短写法：今天 19:00 / 明天 09:00 / 周五 19:00 / 12/12 14:00 / 2027/1/3 08:00 */
export function formatShortDateTime(
  date: Date,
  now = new Date(),
  timeZone = getUserTimeZone(),
): string {
  const zoned = inZone(date, timeZone);
  const time = format(zoned, 'HH:mm');
  const diff = calendarDayDiff(date, now, timeZone);
  if (diff === 0) return `今天 ${time}`;
  if (diff === 1) return `明天 ${time}`;
  if (diff === -1) return `昨天 ${time}`;
  if (diff > 1 && diff < 7) return `${format(zoned, 'EEE', { locale: zhCN })} ${time}`;
  const sameYear = zoned.getFullYear() === inZone(now, timeZone).getFullYear();
  return `${format(zoned, sameYear ? 'MM/dd' : 'yyyy/MM/dd')} ${time}`;
}

/** 2026-12-01 07:40 */
export function formatDateTime(date: Date, timeZone = getUserTimeZone()): string {
  return format(inZone(date, timeZone), 'yyyy-MM-dd HH:mm');
}

/** 列表右侧的短日期：12/01；不是今年时 2025/12/01 */
export function formatShortDate(
  date: Date,
  now = new Date(),
  timeZone = getUserTimeZone(),
): string {
  const zoned = inZone(date, timeZone);
  const sameYear = zoned.getFullYear() === inZone(now, timeZone).getFullYear();
  return format(zoned, sameYear ? 'MM/dd' : 'yyyy/MM/dd');
}

/** 当前月份 2026-12（用量统计的查询参数） */
export function currentMonth(now = new Date(), timeZone = getUserTimeZone()): string {
  return format(inZone(now, timeZone), 'yyyy-MM');
}

/** 2026-12 → 12 月 */
export function formatMonthLabel(month: string): string {
  const parts = month.split('-');
  const value = parts[1] === undefined ? Number.NaN : Number(parts[1]);
  return Number.isNaN(value) ? month : `${value} 月`;
}

/** 把时间转成 <input type="datetime-local"> 的值（该时区的墙上时间）：2026-12-14T09:30 */
export function toDateTimeLocalValue(date: Date, timeZone = getUserTimeZone()): string {
  return format(inZone(date, timeZone), "yyyy-MM-dd'T'HH:mm");
}

const LOCAL_VALUE = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/;

/** 把 datetime-local 的值按时区理解，转成带时区偏移的 RFC 3339；格式不对时返回 undefined。 */
export function fromDateTimeLocalValue(
  value: string,
  timeZone = getUserTimeZone(),
): string | undefined {
  const match = LOCAL_VALUE.exec(value);
  if (!match) return undefined;
  const [, y, mo, d, h, mi, s] = match;
  const zoned = new TZDate(
    Number(y),
    Number(mo) - 1,
    Number(d),
    Number(h),
    Number(mi),
    s === undefined ? 0 : Number(s),
    timeZone,
  );
  if (Number.isNaN(zoned.getTime())) return undefined;
  return format(zoned, "yyyy-MM-dd'T'HH:mm:ssXXX");
}

/** 把 yyyy-MM-dd 当作该时区某天的 0 点（endOfDay 为真时是次日 0 点），转成 RFC 3339。 */
export function dateToRfc3339(
  dateValue: string,
  endOfDay = false,
  timeZone = getUserTimeZone(),
): string | undefined {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateValue);
  if (!match) return undefined;
  const [, y, mo, d] = match;
  const zoned = new TZDate(
    Number(y),
    Number(mo) - 1,
    Number(d) + (endOfDay ? 1 : 0),
    0,
    0,
    0,
    timeZone,
  );
  return format(zoned, "yyyy-MM-dd'T'HH:mm:ssXXX");
}

/** 今天往前 n 天的日期值 yyyy-MM-dd（n = 0 是今天）。 */
export function daysAgoDateValue(
  n: number,
  now = new Date(),
  timeZone = getUserTimeZone(),
): string {
  const zoned = inZone(now, timeZone);
  const target = new TZDate(zoned.getFullYear(), zoned.getMonth(), zoned.getDate() - n, timeZone);
  return format(target, 'yyyy-MM-dd');
}

/** 某时区下的年、月（1–12）、几号、星期几（0 = 周日）和钟点，用于重复规则。 */
export function zonedDateParts(
  date: Date,
  timeZone = getUserTimeZone(),
): {
  year: number;
  month: number;
  monthDay: number;
  weekday: number;
  hour: number;
  minute: number;
} {
  const zoned = inZone(date, timeZone);
  return {
    year: zoned.getFullYear(),
    month: zoned.getMonth() + 1,
    monthDay: zoned.getDate(),
    weekday: zoned.getDay(),
    hour: zoned.getHours(),
    minute: zoned.getMinutes(),
  };
}

/** 录音时长 00:42 / 1:02:03 */
export function formatDuration(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, '0');
  const ss = String(s).padStart(2, '0');
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}
