import { describe, expect, it } from 'vitest';
import { isSingleLink } from './detect-link';

describe('isSingleLink', () => {
  it('整段是一个 http(s) 链接时为真', () => {
    expect(isSingleLink('  https://example.com/rrf?x=1 \n')).toBe(true);
    expect(isSingleLink('这篇不错 https://example.com')).toBe(false);
    expect(isSingleLink('ftp://example.com')).toBe(false);
    expect(isSingleLink('https://')).toBe(false);
  });
});
