import { ERROR_MESSAGES } from '../../../shared/api/errors';
import { compressImage } from '../../../shared/lib/compress-image';
import { showToast } from '../../../shared/lib/toast';
import { QueueStorageError } from '../offline-queue';
import type { RecordingResult } from './useRecorder';
import { useOfflineQueue } from './useOfflineQueue';

export const MAX_FILE_BYTES = 50 * 1024 * 1024;

function timestamp(): string {
  const now = new Date();
  const pad = (n: number): string => String(n).padStart(2, '0');
  return `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
}

function jpegName(name: string): string {
  const dot = name.lastIndexOf('.');
  return `${dot > 0 ? name.slice(0, dot) : name}.jpg`;
}

function reportEnqueueError(err: unknown): void {
  showToast(err instanceof QueueStorageError ? err.message : '保存失败，请重试', 'error');
}

/** 「记」页的保存动作：所有记录都先写进本机离线队列，再立即尝试上传。 */
export function useCaptureActions() {
  const queue = useOfflineQueue();

  /** 保存文字；成功写入队列返回 true（调用方据此清空草稿）。 */
  const saveText = async (text: string): Promise<boolean> => {
    const value = text.trim();
    if (value === '') return false;
    try {
      await queue.enqueue({ kind: 'text', text: value });
      return true;
    } catch (err) {
      reportEnqueueError(err);
      return false;
    }
  };

  /** 选文件 / 拍照后先检查大小：超过 50 MB 直接提示，不上传。 */
  const checkFile = (file: File): boolean => {
    if (file.size > MAX_FILE_BYTES) {
      showToast(ERROR_MESSAGES.FILE_TOO_LARGE ?? '文件太大', 'error');
      return false;
    }
    return true;
  };

  /** 保存文件（图片先压缩到长边 2048px），可附一段文字说明。 */
  const saveFile = async (file: File, caption: string): Promise<boolean> => {
    try {
      let blob: Blob = file;
      let fileName = file.name === '' ? `文件-${timestamp()}` : file.name;
      if (file.type.startsWith('image/')) {
        blob = await compressImage(file);
        if (blob !== file) fileName = jpegName(fileName);
      }
      await queue.enqueue({
        kind: 'file',
        blob,
        fileName,
        mime: blob.type === '' ? file.type : blob.type,
        text: caption.trim() === '' ? undefined : caption.trim(),
      });
      return true;
    } catch (err) {
      reportEnqueueError(err);
      return false;
    }
  };

  /** 保存录音。 */
  const saveRecording = async (result: RecordingResult): Promise<void> => {
    try {
      await queue.enqueue({
        kind: 'file',
        blob: result.blob,
        fileName: `录音-${timestamp()}.${result.extension}`,
        mime: result.mimeType,
      });
      showToast('录音已保存');
    } catch (err) {
      reportEnqueueError(err);
    }
  };

  return { saveText, checkFile, saveFile, saveRecording };
}
