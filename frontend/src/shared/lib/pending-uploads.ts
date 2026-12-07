/*
 * 本机待上传记录的数量。由「记」的离线队列写入，「我」页读取显示；
 * 放在 shared 里，避免 settings 直接依赖 capture。
 */

const listeners = new Set<() => void>();
let count = 0;

export function setPendingUploadCount(next: number): void {
  if (next === count) return;
  count = next;
  for (const listener of listeners) listener();
}

export function getPendingUploadCount(): number {
  return count;
}

export function subscribePendingUploadCount(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
