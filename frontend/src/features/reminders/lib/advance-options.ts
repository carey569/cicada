/*
 * 提前提醒的选项与描述。值是 ISO 8601 时长（P30D、P7D、PT2H），和后端一致；
 * 描述规则和后端 advance_label 相同：整周（不超过 4 周）写「1 周」，其余写天、小时、分钟。
 */

const PATTERN = /^P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?$/;
const DAY_MINUTES = 24 * 60;

/** 表单里列出的常用提前量 */
export const ADVANCE_PRESETS: readonly string[] = ['P30D', 'P7D', 'P3D', 'P1D', 'PT2H', 'PT30M'];
export const MAX_ADVANCE = 5;

/** 时长 → 分钟；格式不对返回 undefined */
export function durationMinutes(value: string): number | undefined {
  const match = PATTERN.exec(value.trim().toUpperCase());
  if (match === null) return undefined;
  const [weeks, days, hours, minutes] = match.slice(1).map((part) => Number(part ?? 0));
  const total = ((weeks ?? 0) * 7 + (days ?? 0)) * DAY_MINUTES + (hours ?? 0) * 60 + (minutes ?? 0);
  return total > 0 ? total : undefined;
}

/** 「30 天」「1 周」「2 小时」「1 天 12 小时」；认不出时原样返回 */
export function describeDuration(value: string): string {
  const total = durationMinutes(value);
  if (total === undefined) return value;
  const days = Math.floor(total / DAY_MINUTES);
  const rest = total % DAY_MINUTES;
  if (days > 0 && rest === 0 && days % 7 === 0 && days <= 28) return `${days / 7} 周`;
  const parts: string[] = [];
  if (days > 0) parts.push(`${days} 天`);
  if (Math.floor(rest / 60) > 0) parts.push(`${Math.floor(rest / 60)} 小时`);
  if (rest % 60 > 0) parts.push(`${rest % 60} 分钟`);
  return parts.join(' ');
}

/** 从早到晚（提前得多的在前），去掉重复和认不出的 */
export function sortAdvance(values: readonly string[]): string[] {
  const seen = new Map<number, string>();
  for (const value of values) {
    const minutes = durationMinutes(value);
    if (minutes !== undefined && !seen.has(minutes)) seen.set(minutes, value.trim().toUpperCase());
  }
  return [...seen.entries()].sort((a, b) => b[0] - a[0]).map(([, value]) => value);
}
