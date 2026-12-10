import { describe, expect, it } from 'vitest';
import { describeDuration, durationMinutes, sortAdvance } from './advance-options';

describe('advance-options', () => {
  it('解析 ISO 8601 时长', () => {
    expect(durationMinutes('P30D')).toBe(30 * 24 * 60);
    expect(durationMinutes('p1w')).toBe(7 * 24 * 60);
    expect(durationMinutes('PT1H30M')).toBe(90);
    expect(durationMinutes('P1M')).toBeUndefined();
    expect(durationMinutes('P0D')).toBeUndefined();
  });

  it('描述和后端一致', () => {
    expect(describeDuration('P7D')).toBe('1 周');
    expect(describeDuration('P30D')).toBe('30 天');
    expect(describeDuration('PT2H')).toBe('2 小时');
    expect(describeDuration('P1DT12H')).toBe('1 天 12 小时');
    expect(describeDuration('PT30M')).toBe('30 分钟');
  });

  it('从早到晚排列并去重', () => {
    expect(sortAdvance(['P7D', 'PT2H', 'P30D', 'P1W', 'x'])).toEqual(['P30D', 'P7D', 'PT2H']);
  });
});
