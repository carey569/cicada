import { useRef, useState } from 'react';
import { errorCode, isAbortError, toUserMessage } from '../../../shared/api/errors';
import { saveBlob } from '../../../shared/lib/save-blob';
import { showToast } from '../../../shared/lib/toast';
import { exportAll } from '../api';
import type { ExportProgress } from '../model';

export interface UseExport {
  start: (password: string) => Promise<boolean>;
  cancel: () => void;
  isExporting: boolean;
  progress: ExportProgress | undefined;
  /** 密码错误等需要显示在表单里的错误 */
  error: string | undefined;
}

function defaultFileName(): string {
  const date = new Date().toISOString().slice(0, 10).replace(/-/g, '');
  return `cicada-export-${date}.zip`;
}

/** 导出全部数据：下载 zip 并触发浏览器保存，过程中显示进度，可以取消。 */
export function useExport(): UseExport {
  const controllerRef = useRef<AbortController | undefined>(undefined);
  const [isExporting, setIsExporting] = useState(false);
  const [progress, setProgress] = useState<ExportProgress | undefined>(undefined);
  const [error, setError] = useState<string | undefined>(undefined);

  const start = async (password: string): Promise<boolean> => {
    const controller = new AbortController();
    controllerRef.current = controller;
    setIsExporting(true);
    setProgress(undefined);
    setError(undefined);
    try {
      const { blob, fileName } = await exportAll(password, controller.signal, setProgress);
      saveBlob(blob, fileName ?? defaultFileName());
      showToast('导出完成');
      return true;
    } catch (err) {
      if (isAbortError(err)) {
        showToast('已取消导出');
      } else if (errorCode(err) === 'LOGIN_FAILED') {
        setError('密码不正确');
      } else {
        setError(toUserMessage(err));
      }
      return false;
    } finally {
      controllerRef.current = undefined;
      setIsExporting(false);
    }
  };

  return {
    start,
    cancel: () => controllerRef.current?.abort(),
    isExporting,
    progress,
    error,
  };
}
