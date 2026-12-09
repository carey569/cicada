import { formatDuration } from '../../../shared/lib/format-date';
import { Button } from '../../../shared/ui/Button';

export interface RecordingBarProps {
  /** 还在等麦克风权限：显示「准备录音…」，「完成」不可点 */
  preparing: boolean;
  elapsedMs: number;
  onCancel: () => void;
  onDone: () => void;
}

/** 录音条：● 00:42 [取消] [完成]。麦克风在用时一直显示，保证随时能停下来。 */
export function RecordingBar({ preparing, elapsedMs, onCancel, onDone }: RecordingBarProps) {
  return (
    <div className="flex items-center gap-3 rounded-md bg-danger-soft px-3 py-1">
      <span aria-hidden="true" className="size-3 animate-pulse rounded-full bg-danger" />
      {preparing ? (
        <span className="flex-1 text-sm">准备录音…</span>
      ) : (
        <span className="flex-1 font-mono tabular-nums" role="timer" aria-label="录音时长">
          {formatDuration(elapsedMs)}
        </span>
      )}
      <span className="sr-only" aria-live="polite">
        {preparing ? '正在打开麦克风' : '正在录音'}
      </span>
      <Button variant="ghost" onClick={onCancel}>
        取消
      </Button>
      <Button variant="primary" onClick={onDone} disabled={preparing}>
        完成
      </Button>
    </div>
  );
}
