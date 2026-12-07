/**
 * 登录后跳回的地址：只接受站内路径，防开放跳转（//evil.com、/\evil.com、https://… 都拒绝）。
 */
export function safeNextPath(next: string | null | undefined): string {
  if (next === null || next === undefined || next === '') return '/';
  if (!next.startsWith('/') || next.startsWith('//') || next.includes('\\')) return '/';
  if (next.startsWith('/login')) return '/';
  return next;
}

/** 跳转登录页的路径，带上 next。 */
export function loginPath(next?: string): string {
  if (next === undefined || next === '/' || next.startsWith('/login')) return '/login';
  return `/login?next=${encodeURIComponent(next)}`;
}
