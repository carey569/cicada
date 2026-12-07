import { useEffect, useSyncExternalStore } from 'react';
import { getPushStatusSnapshot, refreshPushStatus, subscribePushStatus } from '../push-client';
import type { PushStatus } from '../model';

/** 本设备的推送状态；undefined 表示还在检测。 */
export function usePushStatus(): PushStatus | undefined {
  const status = useSyncExternalStore(subscribePushStatus, getPushStatusSnapshot, () => undefined);
  useEffect(() => {
    void refreshPushStatus();
  }, []);
  return status;
}
