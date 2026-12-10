import { describe, expect, it } from 'vitest';
import { describeRepeat, describeRrule, repeatToRrule, rruleToRepeat } from './rrule-options';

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
    // 写死的钟点和提醒时间相同，不影响含义
    expect(rruleToRepeat('FREQ=WEEKLY;BYDAY=MO;BYHOUR=9;BYMINUTE=30', monday, TZ)).toBe('weekly');
    expect(rruleToRepeat('FREQ=DAILY;BYHOUR=09;BYMINUTE=30;BYSECOND=0', monday, TZ)).toBe('daily');
    // UTC 是周日，但北京时间是周一
    expect(rruleToRepeat('FREQ=WEEKLY;BYDAY=MO', new Date('2026-12-13T17:00:00Z'), TZ)).toBe(
      'weekly',
    );
  });

  it('无法识别的 RRULE 归为「自定义」', () => {
    expect(rruleToRepeat('FREQ=WEEKLY;BYDAY=TU', monday, TZ)).toBe('custom');
    // 钟点和提醒时间（09:30）不同，或一天多个钟点
    expect(rruleToRepeat('FREQ=WEEKLY;BYDAY=MO;BYHOUR=10', monday, TZ)).toBe('custom');
    expect(rruleToRepeat('FREQ=DAILY;BYHOUR=9,21', monday, TZ)).toBe('custom');
    expect(rruleToRepeat('FREQ=YEARLY;BYMONTH=12;BYMONTHDAY=15', monday, TZ)).toBe('custom');
    expect(describeRrule('FREQ=HOURLY', monday, TZ)).toBe('自定义（FREQ=HOURLY）');
    expect(describeRrule('FREQ=WEEKLY;BYDAY=MO', monday, TZ)).toBe('每周一');
  });

  it('每年（公历）', () => {
    expect(repeatToRrule('yearly', monday, TZ)).toBe('FREQ=YEARLY;BYMONTH=12;BYMONTHDAY=14');
    expect(rruleToRepeat('FREQ=YEARLY;BYMONTH=12;BYMONTHDAY=14', monday, TZ)).toBe('yearly');
    // 只写 FREQ=YEARLY 时按第一次的日期重复
    expect(rruleToRepeat('FREQ=YEARLY', monday, TZ)).toBe('yearly');
    expect(describeRrule('FREQ=YEARLY', monday, TZ)).toBe('每年 12 月 14 日');
  });
});

describe('农历重复', () => {
  // 北京时间 2027-05-05 08:00 是农历三月廿九
  const birthday = new Date('2027-05-05T00:00:00Z');
  const yearly = 'FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=3;BYMONTHDAY=29';

  it('选项 → RRULE（按提醒时区的农历日期）', () => {
    expect(repeatToRrule('lunarYearly', birthday, TZ)).toBe(yearly);
    expect(repeatToRrule('lunarMonthly', birthday, TZ)).toBe(
      'FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=29',
    );
    // 北京时间 5 月 5 日凌晨 1 点，UTC 还是 5 月 4 日（三月廿八）
    expect(repeatToRrule('lunarYearly', new Date('2027-05-04T17:00:00Z'), TZ)).toBe(yearly);
    // 闰月写作 6L
    expect(repeatToRrule('lunarYearly', new Date('2025-08-01T00:00:00Z'), TZ)).toBe(
      'FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=6L;BYMONTHDAY=8',
    );
  });

  it('RRULE → 选项', () => {
    expect(rruleToRepeat(yearly, birthday, TZ)).toBe('lunarYearly');
    expect(rruleToRepeat(`${yearly};SKIP=BACKWARD;INTERVAL=1`, birthday, TZ)).toBe('lunarYearly');
    // 线上的生日提醒带着 BYHOUR=8;BYMINUTE=0（提醒时间就是 08:00）
    expect(rruleToRepeat(`${yearly};BYHOUR=8;BYMINUTE=0`, birthday, TZ)).toBe('lunarYearly');
    expect(rruleToRepeat('FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=29', birthday, TZ)).toBe(
      'lunarMonthly',
    );
    // 日期对不上、多个日子、除夕、SKIP=OMIT：自定义
    expect(rruleToRepeat('FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=3;BYMONTHDAY=28', birthday, TZ)).toBe(
      'custom',
    );
    expect(rruleToRepeat('FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=1,15', birthday, TZ)).toBe(
      'custom',
    );
    expect(rruleToRepeat('FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=12;BYMONTHDAY=-1', birthday, TZ)).toBe(
      'custom',
    );
    expect(rruleToRepeat(`${yearly};SKIP=OMIT`, birthday, TZ)).toBe('custom');
  });

  it('描述', () => {
    expect(describeRrule(yearly, birthday, TZ)).toBe('每年农历三月廿九');
    expect(describeRepeat('lunarMonthly', birthday, TZ)).toBe('每月农历廿九');
    expect(describeRepeat('lunarYearly', new Date('2025-08-01T00:00:00Z'), TZ)).toBe(
      '每年农历闰六月初八',
    );
    expect(describeRepeat('lunarYearly', undefined, TZ)).toBe('每年（农历）');
  });
});
