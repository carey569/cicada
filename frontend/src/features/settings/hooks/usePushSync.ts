import { useEffect } from 'react';
import { syncPushSubscription } from '../push-client';

let synced = false;

/** 启动时校验推送订阅（每次打开应用一次）。由 app 布局挂载。 */
export function usePushSync(): void {
  useEffect(() => {
    if (synced) return;
    synced = true;
    // 校验失败（离线、未配置推送）不影响使用，下次打开再试
    syncPushSubscription().catch(() => {
      synced = false;
    });
  }, []);
}
