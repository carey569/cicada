import { formatDuration } from '../../../shared/lib/format-date';
import { Button } from '../../../shared/ui/Button';

export interface RecordingBarProps {
  elapsedMs: number;
  onCancel: () => void;
  onDone: () => void;
}

/** 点按模式的录音条：● 00:42 [取消] [完成] */
export function RecordingBar({ elapsedMs, onCancel, onDone }: RecordingBarProps) {
  return (
    <div className="flex items-center gap-3 rounded-md bg-danger-soft px-3 py-1">
      <span aria-hidden="true" className="size-3 animate-pulse rounded-full bg-danger" />
      <span className="flex-1 font-mono tabular-nums" role="timer" aria-label="录音时长">
        {formatDuration(elapsedMs)}
      </span>
      <span className="sr-only" aria-live="polite">
        正在录音
      </span>
      <Button variant="ghost" size="sm" onClick={onCancel}>
        取消
      </Button>
      <Button variant="primary" size="sm" onClick={onDone}>
        完成
      </Button>
    </div>
  );
}
