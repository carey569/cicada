/** 文件大小：482113 → 471 KB */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** 金额（Decimal 字符串）：'12.345678' → ¥12.35 */
export function formatCny(amount: string): string {
  const value = Number(amount);
  return Number.isNaN(value) ? `¥${amount}` : `¥${value.toFixed(2)}`;
}

/** 比例：0.83 → 83% */
export function formatPercent(ratio: number): string {
  return `${Math.round(ratio * 100)}%`;
}

/** 时长（秒）：11520 → 3.2 小时；900 → 15 分钟 */
export function formatHours(seconds: number): string {
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟`;
  return `${(seconds / 3600).toFixed(1)} 小时`;
}
