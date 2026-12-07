import { useSyncExternalStore } from 'react';
import { getPendingUploadCount, subscribePendingUploadCount } from './pending-uploads';

/** 本机待上传的记录数。 */
export function usePendingUploadCount(): number {
  return useSyncExternalStore(subscribePendingUploadCount, getPendingUploadCount, () => 0);
}
