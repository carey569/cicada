import { describe, expect, it } from 'vitest';
import {
  dateToRfc3339,
  formatDayLabel,
  formatDuration,
  formatShortDateTime,
  fromDateTimeLocalValue,
  toDateTimeLocalValue,
} from './format-date';

const TZ = 'Asia/Shanghai';

describe('时区换算', () => {
  it('datetime-local 的值按提醒时区理解，转成带偏移的 RFC 3339', () => {
    expect(fromDateTimeLocalValue('2026-12-14T09:30', TZ)).toBe('2026-12-14T09:30:00+08:00');
    expect(fromDateTimeLocalValue('2026-12-14T09:30', 'UTC')).toBe('2026-12-14T09:30:00Z');
    expect(fromDateTimeLocalValue('不是时间', TZ)).toBeUndefined();
    expect(toDateTimeLocalValue(new Date('2026-12-14T01:30:00Z'), TZ)).toBe('2026-12-14T09:30');
  });

  it('日期筛选转成当天 0 点 / 次日 0 点', () => {
    expect(dateToRfc3339('2026-12-01', false, TZ)).toBe('2026-12-01T00:00:00+08:00');
    expect(dateToRfc3339('2026-12-01', true, TZ)).toBe('2026-12-02T00:00:00+08:00');
  });

  it('按用户时区显示「今天」「明天」「昨天」', () => {
    const now = new Date('2026-12-07T15:00:00Z'); // 北京时间 23:00
    expect(formatShortDateTime(new Date('2026-12-08T01:00:00Z'), now, TZ)).toBe('明天 09:00');
    expect(formatShortDateTime(new Date('2026-12-07T16:30:00Z'), now, TZ)).toBe('明天 00:30');
    expect(formatDayLabel(new Date('2026-12-07T01:00:00Z'), now, TZ)).toBe('今天');
    expect(formatDayLabel(new Date('2026-12-06T01:00:00Z'), now, TZ)).toBe('昨天');
    expect(formatDayLabel(new Date('2026-12-01T01:00:00Z'), now, TZ)).toBe('12月1日');
  });

  it('录音时长', () => {
    expect(formatDuration(42_000)).toBe('00:42');
    expect(formatDuration(3_723_000)).toBe('1:02:03');
  });
});
