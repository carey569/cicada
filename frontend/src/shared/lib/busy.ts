/*
 * 「正在忙」的全局标记：录音、上传、生成回答时设置。
 * 有新版本时，忙碌期间不显示刷新提示，避免刷新打断操作（前端设计 §8.4）。
 */

export type BusyReason = 'recording' | 'uploading' | 'streaming';

const reasons = new Set<BusyReason>();
const listeners = new Set<() => void>();
let snapshot = false;

export function setBusy(reason: BusyReason, busy: boolean): void {
  if (busy) reasons.add(reason);
  else reasons.delete(reason);
  const next = reasons.size > 0;
  if (next !== snapshot) {
    snapshot = next;
    for (const listener of listeners) listener();
  }
}

export function isAppBusy(): boolean {
  return snapshot;
}

export function subscribeBusy(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
