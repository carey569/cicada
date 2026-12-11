import { afterEach, describe, expect, it } from 'vitest';
import { setUserTimeZone } from '../../../shared/lib/timezone';
import { formatAlbumSpan } from './album-span';

const NOW = new Date('2026-12-11T04:00:00Z');

afterEach(() => setUserTimeZone(undefined));

describe('formatAlbumSpan', () => {
  it('同一天只显示一天，跨天显示范围，不是今年的带年份', () => {
    setUserTimeZone('Asia/Shanghai');
    const day = new Date('2026-12-01T02:00:00Z');
    expect(formatAlbumSpan(day, new Date('2026-12-01T12:00:00Z'), NOW)).toBe('12月1日');
    expect(formatAlbumSpan(day, new Date('2026-12-03T02:00:00Z'), NOW)).toBe('12月1日 – 12月3日');
    expect(formatAlbumSpan(new Date('2025-12-30T02:00:00Z'), day, NOW)).toBe(
      '2025年12月30日 – 12月1日',
    );
    expect(formatAlbumSpan(NOW, NOW, NOW)).toBe('今天');
  });
});
