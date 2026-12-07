import { useState } from 'react';
import { showToast } from '../../../shared/lib/toast';

/** 「检查更新」：手动让 Service Worker 检查一次新版本；有新版本时顶部会出现刷新提示。 */
export function useCheckForUpdate(): { check: () => void; isChecking: boolean } {
  const [isChecking, setIsChecking] = useState(false);
  const check = (): void => {
    if (!('serviceWorker' in navigator)) {
      showToast('当前浏览器不支持离线更新');
      return;
    }
    setIsChecking(true);
    navigator.serviceWorker
      .getRegistration()
      .then(async (registration) => {
        if (!registration) {
          showToast('还没有安装离线版本');
          return;
        }
        await registration.update();
        showToast(
          registration.waiting || registration.installing
            ? '发现新版本，请点顶部的「刷新」'
            : '已是最新版本',
        );
      })
      .catch(() => showToast('检查更新失败，请稍后再试', 'error'))
      .finally(() => setIsChecking(false));
  };
  return { check, isChecking };
}
