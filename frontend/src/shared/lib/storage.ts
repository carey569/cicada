/*
 * localStorage 的安全封装：隐私模式或存储被禁用时不抛异常。
 * 只存非敏感的小数据（主题、草稿、推送订阅 id），不存任何凭证。
 */

export function readLocal(key: string): string | undefined {
  try {
    return globalThis.localStorage.getItem(key) ?? undefined;
  } catch {
    return undefined;
  }
}

export function writeLocal(key: string, value: string): void {
  try {
    globalThis.localStorage.setItem(key, value);
  } catch {
    // 存储不可用或已满：忽略，功能降级为不持久化
  }
}

export function removeLocal(key: string): void {
  try {
    globalThis.localStorage.removeItem(key);
  } catch {
    // 同上
  }
}
