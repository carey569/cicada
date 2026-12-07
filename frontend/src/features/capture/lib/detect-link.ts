/**
 * 去掉首尾空白后整段是一个 http(s) 链接时，「记」页提示「将保存为链接」。
 * 真正的类型判断由后端做，这里只是提示。
 */
export function isSingleLink(text: string): boolean {
  const value = text.trim();
  if (!/^https?:\/\/\S+$/i.test(value)) return false;
  try {
    const url = new URL(value);
    return url.hostname !== '';
  } catch {
    return false;
  }
}
