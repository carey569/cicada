import { useToasts } from '../lib/useToasts';

/** 轻提示的显示区域，同时是 aria-live 播报区域。放在布局底部导航之上。 */
export function ToastViewport() {
  const toasts = useToasts();
  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed inset-x-0 bottom-[calc(var(--cc-tabbar-height)+env(safe-area-inset-bottom)+0.75rem)] z-40 flex flex-col items-center gap-2 px-4"
    >
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className={`rounded-md px-4 py-2 text-sm shadow-lg ${toast.tone === 'error' ? 'bg-danger text-on-primary' : 'bg-fg text-bg'}`}
        >
          {toast.message}
        </div>
      ))}
    </div>
  );
}
