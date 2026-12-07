import { newId } from './uuid';

/*
 * 轻提示。显示在页面底部，同时作为 aria-live 区域播报（录音已保存、提醒已创建……）。
 */

export interface Toast {
  id: string;
  message: string;
  tone: 'info' | 'error';
}

const DURATION_MS = 3000;
const listeners = new Set<() => void>();
let toasts: readonly Toast[] = [];

function emit(): void {
  for (const listener of listeners) listener();
}

export function showToast(message: string, tone: Toast['tone'] = 'info'): void {
  const toast: Toast = { id: newId(), message, tone };
  toasts = [...toasts.slice(-2), toast];
  emit();
  setTimeout(() => dismissToast(toast.id), DURATION_MS);
}

export function dismissToast(id: string): void {
  const next = toasts.filter((toast) => toast.id !== id);
  if (next.length !== toasts.length) {
    toasts = next;
    emit();
  }
}

export function getToasts(): readonly Toast[] {
  return toasts;
}

export function subscribeToasts(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
