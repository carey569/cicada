import { useState } from 'react';
import { formatBytes } from '../../../shared/lib/format-number';
import { BottomSheet } from '../../../shared/ui/BottomSheet';
import { Button } from '../../../shared/ui/Button';
import { Icon } from '../../../shared/ui/Icon';
import type { SaveProgress, SelectedAttachment } from '../model';

export interface AttachmentSheetProps {
  /** 选中的照片或文件；为空时面板关闭 */
  items: readonly SelectedAttachment[];
  /** 正在保存时的进度 */
  progress: SaveProgress | undefined;
  onRemove: (id: string) => void;
  onSave: (caption: string) => void;
  onCancel: () => void;
}

/**
 * 选中照片或文件后弹出：预览 + 可选的文字说明 + 保存。
 * 多选时每个文件存成一条记录，说明加到每一条上；保存前可以去掉选错的。
 * 每次选择由调用方换一个 key，上一次写的说明随之清空。
 */
export function AttachmentSheet({
  items,
  progress,
  onRemove,
  onSave,
  onCancel,
}: AttachmentSheetProps) {
  const [caption, setCaption] = useState('');
  const saving = progress !== undefined;
  const [single] = items;
  // 批量保存过程中剩下一个时仍按多选显示，版式不跳
  const multiple = items.length > 1 || (progress !== undefined && progress.total > 1);

  let saveLabel = '保存';
  if (progress !== undefined && progress.total > 1) {
    saveLabel = `正在保存 ${Math.min(progress.done + 1, progress.total)}/${progress.total}…`;
  }

  return (
    <BottomSheet
      open={items.length > 0}
      title={multiple ? `保存附件（${items.length} 个）` : '保存附件'}
      onClose={onCancel}
    >
      <div className="flex flex-col gap-3">
        {multiple ? (
          <ul aria-label="选中的附件" className="grid grid-cols-4 gap-2">
            {items.map((item, index) => (
              <li
                key={item.id}
                className="relative aspect-square overflow-hidden rounded-md bg-surface-2"
              >
                {item.previewUrl !== undefined ? (
                  <img
                    src={item.previewUrl}
                    alt={`第 ${index + 1} 张：${item.file.name}`}
                    loading="lazy"
                    decoding="async"
                    className="size-full object-cover"
                  />
                ) : (
                  <div className="flex size-full flex-col items-center justify-center gap-1 p-1 text-muted">
                    <Icon name="file" />
                    <span className="w-full truncate text-center text-xs">{item.file.name}</span>
                  </div>
                )}
                <button
                  type="button"
                  aria-label={`移除第 ${index + 1} 个`}
                  disabled={saving}
                  onClick={() => onRemove(item.id)}
                  className="absolute top-1 right-1 flex size-8 items-center justify-center rounded-full bg-overlay text-white disabled:opacity-50"
                >
                  <Icon name="close" className="size-4" />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          single &&
          (single.previewUrl !== undefined ? (
            <img
              src={single.previewUrl}
              alt="待保存的图片"
              className="max-h-60 rounded-md object-contain"
            />
          ) : (
            <p className="rounded-md bg-surface-2 p-3 text-sm">
              {single.file.name}（{formatBytes(single.file.size)}）
            </p>
          ))
        )}
        <label className="flex flex-col gap-1">
          <span className="text-sm text-muted">加一段说明（可选）</span>
          <textarea
            value={caption}
            onChange={(event) => setCaption(event.target.value)}
            rows={2}
            disabled={saving}
            className="rounded-sm border border-border bg-surface px-3 py-2"
          />
        </label>
        {multiple && (
          <p className="text-sm text-muted">每个文件存成一条记录，说明会加到每一条上。</p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" disabled={saving} onClick={onCancel}>
            取消
          </Button>
          <Button variant="primary" disabled={saving} onClick={() => onSave(caption)}>
            {saveLabel}
          </Button>
        </div>
      </div>
    </BottomSheet>
  );
}
