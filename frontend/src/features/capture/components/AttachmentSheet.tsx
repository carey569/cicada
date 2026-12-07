import { useState } from 'react';
import { formatBytes } from '../../../shared/lib/format-number';
import { BottomSheet } from '../../../shared/ui/BottomSheet';
import { Button } from '../../../shared/ui/Button';

export interface AttachmentSheetProps {
  file: File | undefined;
  /** 图片预览的 object URL（由打开面板的一方创建和回收） */
  previewUrl: string | undefined;
  isSaving: boolean;
  onSave: (caption: string) => void;
  onCancel: () => void;
}

/** 选中照片或文件后弹出：预览 + 可选的文字说明 + 保存。 */
export function AttachmentSheet({
  file,
  previewUrl,
  isSaving,
  onSave,
  onCancel,
}: AttachmentSheetProps) {
  const [caption, setCaption] = useState('');
  const handleCancel = (): void => {
    setCaption('');
    onCancel();
  };

  return (
    <BottomSheet open={file !== undefined} title="保存附件" onClose={handleCancel}>
      {file && (
        <div className="flex flex-col gap-3">
          {previewUrl !== undefined ? (
            <img
              src={previewUrl}
              alt="待保存的图片"
              className="max-h-60 rounded-md object-contain"
            />
          ) : (
            <p className="rounded-md bg-surface-2 p-3 text-sm">
              {file.name}（{formatBytes(file.size)}）
            </p>
          )}
          <label className="flex flex-col gap-1">
            <span className="text-sm text-muted">加一段说明（可选）</span>
            <textarea
              value={caption}
              onChange={(event) => setCaption(event.target.value)}
              rows={2}
              className="rounded-sm border border-border bg-surface px-3 py-2"
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={handleCancel}>
              取消
            </Button>
            <Button
              variant="primary"
              disabled={isSaving}
              onClick={() => {
                onSave(caption);
                setCaption('');
              }}
            >
              保存
            </Button>
          </div>
        </div>
      )}
    </BottomSheet>
  );
}
