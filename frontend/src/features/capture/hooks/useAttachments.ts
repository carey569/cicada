import { useEffect, useRef, useState } from 'react';
import { ERROR_MESSAGES } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { newId } from '../../../shared/lib/uuid';
import type { SaveProgress, SelectedAttachment } from '../model';

export const MAX_FILE_BYTES = 50 * 1024 * 1024;
/** 一次最多选多少个：每个文件都会存成一条记录、各做一次识别 */
export const MAX_BATCH_FILES = 20;

/** 记住上次是否选了「原图」 */
export const ORIGINAL_PHOTOS_KEY = 'cicada.capture.original-photos';

/** 把一个文件写进离线队列；成功返回 true，失败时自己提示原因。 */
export type SaveFile = (
  file: File,
  caption: string,
  options: { original: boolean },
) => Promise<boolean>;

function readOriginalPreference(): boolean {
  try {
    return localStorage.getItem(ORIGINAL_PHOTOS_KEY) === '1';
  } catch {
    return false;
  }
}

function writeOriginalPreference(value: boolean): void {
  try {
    if (value) localStorage.setItem(ORIGINAL_PHOTOS_KEY, '1');
    else localStorage.removeItem(ORIGINAL_PHOTOS_KEY);
  } catch {
    // 无痕模式等存不了时只在本次生效
  }
}

export interface UseAttachments {
  items: readonly SelectedAttachment[];
  /** 每次选择换一个值：保存附件面板用它作 key，上一次写的说明随之清空 */
  batchKey: number;
  /** 正在保存时的进度，没在保存时为 undefined */
  progress: SaveProgress | undefined;
  /** 照片按原图上传（不压缩）；记住上次的选择 */
  original: boolean;
  setOriginal: (value: boolean) => void;
  choose: (files: readonly File[]) => void;
  remove: (id: string) => void;
  cancel: () => void;
  save: (caption: string) => Promise<void>;
}

/**
 * 选中待保存的照片和文件（可以多选）：超过 50 MB 的跳过，一次最多保留 20 个。
 * 保存时逐个写进离线队列，每个文件一条记录，都带上同一段说明；
 * 中途失败（如本机空间不足）就停下，没保存的留在面板里，可以再点保存。
 * 可以选「原图」：照片不压缩原样上传，选择会记住，下次默认沿用。
 */
export function useAttachments(saveFile: SaveFile): UseAttachments {
  const [items, setItems] = useState<SelectedAttachment[]>([]);
  const [batchKey, setBatchKey] = useState(0);
  const [progress, setProgress] = useState<SaveProgress | undefined>(undefined);
  const [original, setOriginalState] = useState(readOriginalPreference);
  const savingRef = useRef(false);
  // 还没回收的预览地址，离开页面时统一回收
  const urlsRef = useRef(new Set<string>());

  useEffect(() => {
    const urls = urlsRef.current;
    return () => {
      for (const url of urls) URL.revokeObjectURL(url);
      urls.clear();
    };
  }, []);

  const release = (item: SelectedAttachment): void => {
    if (item.previewUrl === undefined) return;
    URL.revokeObjectURL(item.previewUrl);
    urlsRef.current.delete(item.previewUrl);
  };

  const choose = (files: readonly File[]): void => {
    if (savingRef.current) return;
    const fitting = files.filter((file) => file.size <= MAX_FILE_BYTES);
    const skipped = files.length - fitting.length;
    if (skipped > 0) {
      showToast(
        files.length === 1
          ? (ERROR_MESSAGES.FILE_TOO_LARGE ?? '文件太大')
          : `${skipped} 个文件超过 50 MB，已跳过`,
        'error',
      );
    }
    if (fitting.length > MAX_BATCH_FILES) {
      showToast(`一次最多保存 ${MAX_BATCH_FILES} 个，已保留前 ${MAX_BATCH_FILES} 个`);
    }
    const chosen = fitting.slice(0, MAX_BATCH_FILES).map((file): SelectedAttachment => {
      const previewUrl = file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined;
      if (previewUrl !== undefined) urlsRef.current.add(previewUrl);
      return { id: newId(), file, previewUrl };
    });
    if (chosen.length === 0) return;
    for (const item of items) release(item);
    setItems(chosen);
    setBatchKey((key) => key + 1);
  };

  const remove = (id: string): void => {
    if (savingRef.current) return;
    const target = items.find((item) => item.id === id);
    if (!target) return;
    release(target);
    setItems(items.filter((item) => item.id !== id));
  };

  const cancel = (): void => {
    if (savingRef.current) return;
    for (const item of items) release(item);
    setItems([]);
  };

  const setOriginal = (value: boolean): void => {
    setOriginalState(value);
    writeOriginalPreference(value);
  };

  const save = async (caption: string): Promise<void> => {
    if (savingRef.current || items.length === 0) return;
    savingRef.current = true;
    const batch = items;
    setProgress({ done: 0, total: batch.length });
    try {
      for (const [index, item] of batch.entries()) {
        if (!(await saveFile(item.file, caption, { original }))) break;
        release(item);
        setItems((current) => current.filter((entry) => entry.id !== item.id));
        setProgress({ done: index + 1, total: batch.length });
      }
    } finally {
      savingRef.current = false;
      setProgress(undefined);
    }
  };

  return { items, batchKey, progress, original, setOriginal, choose, remove, cancel, save };
}
