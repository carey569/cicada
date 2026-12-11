import { ApiError } from '../../shared/api/api-error';
import { createTextRecord, uploadRecordFile } from './api';
import { OfflineQueue, QueueStorageError, createIdbStore, type UploadFn } from './offline-queue';

const MB = 1024 * 1024;
let persistRequested = false;
let instance: OfflineQueue | undefined;

/** 把一条本地条目传到后端：文字走 POST /records，文件走 POST /records/files。 */
export const uploadPendingCapture: UploadFn = async (item, onProgress, signal) => {
  if (item.kind === 'text') {
    await createTextRecord(
      { text: item.text ?? '', capturedAt: item.capturedAt, idempotencyKey: item.idempotencyKey },
      signal,
    );
    onProgress(1);
    return;
  }
  if (!item.blob) throw new ApiError('INVALID_ARGUMENT', '本地文件丢失', 400);
  await uploadRecordFile({
    blob: item.blob,
    fileName: item.fileName ?? 'file',
    caption: item.text,
    capturedAt: item.capturedAt,
    takenAt: item.takenAt,
    idempotencyKey: item.idempotencyKey,
    onProgress: (loaded, total) => onProgress(total > 0 ? loaded / total : 0),
    signal,
  });
};

/** 首次入队时申请持久存储；入队前检查剩余空间。 */
async function checkStorage(bytes: number): Promise<void> {
  if (!('storage' in navigator)) return;
  const storage = navigator.storage;
  if (!persistRequested) {
    persistRequested = true;
    void storage.persist().catch(() => false);
  }
  const { quota, usage } = await storage.estimate();
  if (quota !== undefined && usage !== undefined && quota - usage < bytes * 1.2 + MB) {
    throw new QueueStorageError();
  }
}

/** 全局唯一的离线队列。 */
export function getOfflineQueue(): OfflineQueue {
  instance ??= new OfflineQueue({
    store: createIdbStore(),
    upload: uploadPendingCapture,
    isOnline: () => navigator.onLine,
    checkStorage,
  });
  return instance;
}
