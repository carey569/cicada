import { describe, expect, it } from 'vitest';
import { describeRrule, repeatToRrule, rruleToRepeat } from './rrule-options';

const TZ = 'Asia/Shanghai';
// 2026-12-14 是周一（北京时间 09:30）
const monday = new Date('2026-12-14T01:30:00Z');

describe('RRULE 与「重复」选项互转', () => {
  it('选项 → RRULE', () => {
    expect(repeatToRrule('none', monday, TZ)).toBeUndefined();
    expect(repeatToRrule('daily', monday, TZ)).toBe('FREQ=DAILY');
    expect(repeatToRrule('weekdays', monday, TZ)).toBe('FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR');
    expect(repeatToRrule('weekly', monday, TZ)).toBe('FREQ=WEEKLY;BYDAY=MO');
    expect(repeatToRrule('monthly', monday, TZ)).toBe('FREQ=MONTHLY;BYMONTHDAY=14');
    expect(repeatToRrule('custom', monday, TZ, ' RRULE:FREQ=HOURLY;INTERVAL=2 ')).toBe(
      'FREQ=HOURLY;INTERVAL=2',
    );
  });

  it('RRULE → 选项（按提醒时区判断当天星期几和几号）', () => {
    expect(rruleToRepeat(undefined, monday, TZ)).toBe('none');
    expect(rruleToRepeat('FREQ=DAILY', monday, TZ)).toBe('daily');
    expect(rruleToRepeat('FREQ=WEEKLY;BYDAY=FR,MO,TU,WE,TH', monday, TZ)).toBe('weekdays');
    expect(rruleToRepeat('FREQ=WEEKLY;BYDAY=MO', monday, TZ)).toBe('weekly');
    expect(rruleToRepeat('FREQ=MONTHLY;BYMONTHDAY=14', monday, TZ)).toBe('monthly');
    // UTC 是周日，但北京时间是周一
    expect(rruleToRepeat('FREQ=WEEKLY;BYDAY=MO', new Date('2026-12-13T17:00:00Z'), TZ)).toBe(
      'weekly',
    );
  });

  it('无法识别的 RRULE 归为「自定义」', () => {
    expect(rruleToRepeat('FREQ=WEEKLY;BYDAY=TU', monday, TZ)).toBe('custom');
    expect(rruleToRepeat('FREQ=WEEKLY;BYDAY=MO;BYHOUR=9', monday, TZ)).toBe('custom');
    expect(rruleToRepeat('FREQ=YEARLY', monday, TZ)).toBe('custom');
    expect(describeRrule('FREQ=YEARLY', monday, TZ)).toBe('自定义（FREQ=YEARLY）');
    expect(describeRrule('FREQ=WEEKLY;BYDAY=MO', monday, TZ)).toBe('每周一');
  });
});
