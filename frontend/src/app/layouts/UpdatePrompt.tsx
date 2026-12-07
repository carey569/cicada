import { useRegisterSW } from 'virtual:pwa-register/react';
import { useIsAppBusy } from '../../shared/lib/useIsAppBusy';

/**
 * 新版本提示：有新版本等待激活时显示「有新版本」+「刷新」，点击后让 SW 跳过等待并刷新页面。
 * 正在录音、上传或生成回答时不显示，结束后再显示。
 */
export function UpdatePrompt() {
  const {
    needRefresh: [needRefresh],
    updateServiceWorker,
  } = useRegisterSW();
  const busy = useIsAppBusy();
  if (!needRefresh || busy) return null;
  return (
    <div
      role="status"
      className="flex items-center justify-center gap-3 bg-primary-soft px-4 py-1.5 text-sm"
    >
      有新版本
      <button
        type="button"
        onClick={() => void updateServiceWorker(true)}
        className="min-h-9 rounded-sm px-2 font-medium text-primary"
      >
        刷新
      </button>
    </div>
  );
}
