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
  /** 照片按原图上传（不压缩） */
  original: boolean;
  onOriginalChange: (original: boolean) => void;
  onRemove: (id: string) => void;
  onSave: (caption: string) => void;
  onCancel: () => void;
}

/**
 * 选中照片或文件后弹出：预览 + 可选的文字说明 + 保存。
 * 多选时每个文件存成一条记录，说明加到每一条上；保存前可以去掉选错的。
 * 有照片时可以勾选「原图」：不压缩，原文件（含拍摄信息和定位）原样上传。
 * 每次选择由调用方换一个 key，上一次写的说明随之清空。
 */
export function AttachmentSheet({
  items,
  progress,
  original,
  onOriginalChange,
  onRemove,
  onSave,
  onCancel,
}: AttachmentSheetProps) {
  const [caption, setCaption] = useState('');
  const saving = progress !== undefined;
  const [single] = items;
  // 批量保存过程中剩下一个时仍按多选显示，版式不跳
  const multiple = items.length > 1 || (progress !== undefined && progress.total > 1);
  const photoBytes = items
    .filter((item) => item.file.type.startsWith('image/'))
    .reduce((sum, item) => sum + item.file.size, 0);
  const hasPhotos = items.some((item) => item.file.type.startsWith('image/'));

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
        {hasPhotos && (
          <label className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              checked={original}
              disabled={saving}
              onChange={(event) => onOriginalChange(event.target.checked)}
              className="mt-0.5 size-5 accent-primary"
            />
            <span className="flex flex-col">
              <span>原图（{formatBytes(photoBytes)}）</span>
              <span className="text-muted">
                {original
                  ? '不压缩，保留拍摄信息和定位，占用的流量和空间更多'
                  : '不勾选时照片压缩到长边 2048 像素再上传'}
              </span>
            </span>
          </label>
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
