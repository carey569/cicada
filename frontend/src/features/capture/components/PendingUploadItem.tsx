import { ERROR_MESSAGES } from '../../../shared/api/errors';
import { formatTime } from '../../../shared/lib/format-date';
import { Button } from '../../../shared/ui/Button';
import { Icon } from '../../../shared/ui/Icon';
import { RECORD_KIND_ICONS, RECORD_KIND_LABELS } from '../../library';
import { pendingKind, pendingTitle } from '../lib/pending-view';
import type { PendingCapture } from '../model';

export interface PendingUploadItemProps {
  item: PendingCapture;
  /** 上传进度 0–1；没有在上传时为 undefined */
  progress: number | undefined;
  onRetry: (localId: string) => void;
  onRemove: (localId: string) => void;
}

function statusText(item: PendingCapture, progress: number | undefined): string {
  if (item.status === 'uploading') {
    return progress === undefined ? '上传中' : `上传中 ${Math.round(progress * 100)}%`;
  }
  if (item.status === 'failed') {
    const reason =
      item.lastErrorCode === undefined ? undefined : ERROR_MESSAGES[item.lastErrorCode];
    return reason === undefined ? '上传失败' : `上传失败：${reason}`;
  }
  if (item.lastErrorCode === 'UNAUTHENTICATED') return '待上传（登录后继续）';
  return item.attempts > 0 ? '待上传（稍后自动重试）' : '待上传';
}

/** 时间线上的本地条目：待上传 / 上传中 37% / 上传失败 [重试] [删除] */
export function PendingUploadItem({ item, progress, onRetry, onRemove }: PendingUploadItemProps) {
  const kind = pendingKind(item);
  const failed = item.status === 'failed';
  return (
    <li className="flex items-start gap-3 border-b border-border px-4 py-3">
      <Icon name="upload" className="mt-0.5 size-5 shrink-0 text-muted" />
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-2 text-sm text-muted">
          <time dateTime={item.capturedAt}>{formatTime(new Date(item.capturedAt))}</time>
          <Icon name={RECORD_KIND_ICONS[kind]} className="size-4" />
          <span>{RECORD_KIND_LABELS[kind]}</span>
        </p>
        <p className="truncate">{pendingTitle(item)}</p>
        <p className={`text-sm ${failed ? 'text-danger' : 'text-muted'}`}>
          {statusText(item, progress)}
        </p>
        {item.status === 'uploading' && progress !== undefined && (
          <progress
            value={progress}
            max={1}
            aria-label="上传进度"
            className="mt-1 h-1 w-full accent-primary"
          />
        )}
      </div>
      {item.status !== 'uploading' && (failed || item.attempts > 0) && (
        <div className="flex shrink-0 gap-1">
          {!failed || item.lastErrorCode === undefined ? (
            <Button size="sm" onClick={() => onRetry(item.localId)}>
              重试
            </Button>
          ) : null}
          <Button size="sm" variant="danger" onClick={() => onRemove(item.localId)}>
            删除
          </Button>
        </div>
      )}
    </li>
  );
}
