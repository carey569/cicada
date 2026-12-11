import { dayKey, formatDayLabel } from '../../../shared/lib/format-date';

/**
 * 相册的时间范围：同一天显示一天（「12月1日」），跨天显示「12月1日 – 12月3日」。
 * 今天、昨天按「今天」「昨天」显示；不是今年的带上年份。
 */
export function formatAlbumSpan(startedAt: Date, endedAt: Date, now = new Date()): string {
  const start = formatDayLabel(startedAt, now);
  if (dayKey(startedAt) === dayKey(endedAt)) return start;
  return `${start} – ${formatDayLabel(endedAt, now)}`;
}
