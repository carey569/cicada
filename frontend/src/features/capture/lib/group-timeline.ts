import { dayKey, formatDayLabel } from '../../../shared/lib/format-date';
import type { TimelineDay, TimelineEntry } from '../model';

/** 时间线按天分组，最新在上（输入已按时间倒序）。 */
export function groupByDay(entries: readonly TimelineEntry[], now = new Date()): TimelineDay[] {
  const days: TimelineDay[] = [];
  for (const entry of entries) {
    const key = dayKey(entry.capturedAt);
    const last = days[days.length - 1];
    if (last && last.key === key) {
      last.entries.push(entry);
    } else {
      days.push({ key, label: formatDayLabel(entry.capturedAt, now), entries: [entry] });
    }
  }
  return days;
}
