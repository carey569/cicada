import { useSyncExternalStore } from 'react';
import type { NewCapture, PendingCapture } from '../model';
import { getOfflineQueue } from '../queue-instance';

export interface UseOfflineQueue {
  items: readonly PendingCapture[];
  progress: Readonly<Record<string, number>>;
  enqueue: (capture: NewCapture) => Promise<PendingCapture>;
  retry: (localId: string) => void;
  remove: (localId: string) => void;
}

/** 本机待上传的记录（IndexedDB）。 */
export function useOfflineQueue(): UseOfflineQueue {
  const queue = getOfflineQueue();
  const snapshot = useSyncExternalStore(queue.subscribe, queue.getSnapshot, queue.getSnapshot);
  return {
    items: snapshot.items,
    progress: snapshot.progress,
    enqueue: (capture) => queue.enqueue(capture),
    retry: (localId) => void queue.retry(localId),
    remove: (localId) => void queue.remove(localId),
  };
}
