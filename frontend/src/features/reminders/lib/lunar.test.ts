import { describe, expect, it } from 'vitest';
import { lunarDayName, lunarMonthName, toLunar } from './lunar';

/** 期望值取自后端的 borax（数据表也由它生成） */
const CASES: readonly [string, number, boolean, number][] = [
  ['1900-01-31', 1, false, 1],
  // 浏览器 Intl 在这几天差一天
  ['2027-02-05', 12, false, 29],
  ['2027-02-06', 1, false, 1],
  ['2030-02-02', 12, false, 30],
  ['2030-02-03', 1, false, 1],
  // 2025 年闰六月
  ['2025-07-24', 6, false, 30],
  ['2025-07-25', 6, true, 1],
  ['2025-08-22', 6, true, 29],
  ['2025-08-23', 7, false, 1],
  // 2033 年闰十一月
  ['2033-12-22', 11, true, 1],
  ['2034-01-19', 11, true, 29],
  ['2027-05-05', 3, false, 29],
  ['2027-11-16', 10, false, 19],
  ['2027-01-05', 11, false, 28],
  ['2027-11-29', 11, false, 2],
  ['2101-01-28', 12, false, 29],
];

function parse(value: string): [number, number, number] {
  const [year = 0, month = 0, day = 0] = value.split('-').map(Number);
  return [year, month, day];
}

describe('toLunar', () => {
  it.each(CASES)('%s → %i 月（闰 %s）%i 日', (solar, month, leap, day) => {
    expect(toLunar(...parse(solar))).toEqual({ month, leap, day });
  });

  it('超出数据范围返回 undefined', () => {
    expect(toLunar(1900, 1, 30)).toBeUndefined();
    expect(toLunar(2101, 1, 29)).toBeUndefined();
  });
});

describe('农历名称', () => {
  it('月份', () => {
    expect(lunarMonthName(1, false)).toBe('正月');
    expect(lunarMonthName(11, false)).toBe('十一月');
    expect(lunarMonthName(12, false)).toBe('腊月');
    expect(lunarMonthName(6, true)).toBe('闰六月');
  });

  it('日子', () => {
    expect([1, 10, 11, 19, 20, 21, 29, 30].map(lunarDayName)).toEqual([
      '初一',
      '初十',
      '十一',
      '十九',
      '二十',
      '廿一',
      '廿九',
      '三十',
    ]);
  });
});
