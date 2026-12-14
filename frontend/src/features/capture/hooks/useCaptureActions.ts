import { compressImage } from '../../../shared/lib/compress-image';
import { readTakenAt } from '../../../shared/lib/exif-time';
import { showToast } from '../../../shared/lib/toast';
import { QueueStorageError } from '../offline-queue';
import type { RecordingResult } from './useRecorder';
import { useOfflineQueue } from './useOfflineQueue';

function timestamp(): string {
  const now = new Date();
  const pad = (n: number): string => String(n).padStart(2, '0');
  return `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
}

function jpegName(name: string): string {
  const dot = name.lastIndexOf('.');
  return `${dot > 0 ? name.slice(0, dot) : name}.jpg`;
}

/** 服务器能直接接收的图片类型：选「原图」时原样上传（含 iPhone 的 HEIC）；其它类型仍转成 JPEG。 */
const ORIGINAL_IMAGE_TYPES: ReadonlySet<string> = new Set([
  'image/jpeg',
  'image/png',
  'image/webp',
  'image/gif',
  'image/heic',
]);

export interface SaveFileOptions {
  /** 原图：照片不压缩，原文件（含 EXIF 里的拍摄信息和定位）原样上传 */
  original?: boolean;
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

  /** 保存文件（图片先读出拍摄时间，不要原图时再压缩到长边 2048px），可附一段文字说明。 */
  const saveFile = async (
    file: File,
    caption: string,
    options: SaveFileOptions = {},
  ): Promise<boolean> => {
    try {
      let blob: Blob = file;
      let fileName = file.name === '' ? `文件-${timestamp()}` : file.name;
      let takenAt: string | undefined;
      if (file.type.startsWith('image/')) {
        // 压缩会丢掉 EXIF，拍摄时间要先读出来
        takenAt = await readTakenAt(file);
        const keepOriginal = options.original === true && ORIGINAL_IMAGE_TYPES.has(file.type);
        if (!keepOriginal) {
          blob = await compressImage(file);
          if (blob !== file) fileName = jpegName(fileName);
        }
      }
      await queue.enqueue({
        kind: 'file',
        blob,
        fileName,
        mime: blob.type === '' ? file.type : blob.type,
        text: caption.trim() === '' ? undefined : caption.trim(),
        takenAt,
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

  return { saveText, saveFile, saveRecording };
}
