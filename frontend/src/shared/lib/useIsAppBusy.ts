import { useSyncExternalStore } from 'react';
import { isAppBusy, subscribeBusy } from './busy';

/** 是否有录音、上传或回答正在进行。 */
export function useIsAppBusy(): boolean {
  return useSyncExternalStore(subscribeBusy, isAppBusy, () => false);
}
