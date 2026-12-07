import { describe, expect, it } from 'vitest';
import { loginPath, safeNextPath } from './safe-next';

describe('safeNextPath', () => {
  it('只接受站内路径', () => {
    expect(safeNextPath('/reminders/45?pendingAction=complete')).toBe(
      '/reminders/45?pendingAction=complete',
    );
    expect(safeNextPath('https://evil.example')).toBe('/');
    expect(safeNextPath('//evil.example')).toBe('/');
    expect(safeNextPath('/\\evil.example')).toBe('/');
    expect(safeNextPath('/login?next=/x')).toBe('/');
    expect(safeNextPath(null)).toBe('/');
  });

  it('loginPath 带上当前路径', () => {
    expect(loginPath('/library?tag=跑步')).toBe(
      `/login?next=${encodeURIComponent('/library?tag=跑步')}`,
    );
    expect(loginPath('/')).toBe('/login');
  });
});
