import { useState, type FormEvent } from 'react';
import { formatBytes } from '../../../shared/lib/format-number';
import { BottomSheet } from '../../../shared/ui/BottomSheet';
import { Button } from '../../../shared/ui/Button';
import { useExport } from '../hooks/useExport';

/** 导出全部数据（zip：Markdown + JSON + 原文件）。导出前再输一次密码。 */
export function ExportButton() {
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState('');
  const exporter = useExport();

  const handleClose = (): void => {
    if (exporter.isExporting) exporter.cancel();
    setOpen(false);
    setPassword('');
  };

  const handleSubmit = (event: FormEvent): void => {
    event.preventDefault();
    if (password === '' || exporter.isExporting) return;
    void exporter.start(password).then((ok) => {
      if (ok) {
        setOpen(false);
        setPassword('');
      }
    });
  };

  const progress = exporter.progress;
  return (
    <>
      <Button onClick={() => setOpen(true)} className="self-start">
        导出全部数据
      </Button>
      <BottomSheet open={open} title="导出全部数据" onClose={handleClose}>
        <form onSubmit={handleSubmit} className="flex flex-col gap-3">
          <p className="text-sm text-muted">
            导出包含你的全部记录、对话和提醒。为了安全，请再输入一次密码。
          </p>
          <label className="flex flex-col gap-1">
            <span className="text-sm">密码</span>
            <input
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              disabled={exporter.isExporting}
              aria-invalid={exporter.error !== undefined}
              className="min-h-touch rounded-sm border border-border bg-surface px-3"
            />
          </label>
          {exporter.error !== undefined && (
            <p role="alert" className="text-sm text-danger">
              {exporter.error}
            </p>
          )}
          {exporter.isExporting && (
            <p aria-live="polite" className="text-sm text-muted">
              正在导出
              {progress &&
                `：已下载 ${formatBytes(progress.loaded)}${progress.total === undefined ? '' : ` / ${formatBytes(progress.total)}`}`}
              …
            </p>
          )}
          <div className="flex gap-2">
            <Button
              type="submit"
              variant="primary"
              disabled={password === '' || exporter.isExporting}
            >
              开始导出
            </Button>
            {exporter.isExporting && (
              <Button variant="ghost" onClick={exporter.cancel}>
                取消
              </Button>
            )}
          </div>
        </form>
      </BottomSheet>
    </>
  );
}
