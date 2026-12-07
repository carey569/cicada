import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { formatDuration } from '../../../shared/lib/format-date';
import { showToast } from '../../../shared/lib/toast';
import { Icon } from '../../../shared/ui/Icon';
import type { RecordingResult, UseRecorder } from '../hooks/useRecorder';

export interface RecordButtonProps {
  recorder: UseRecorder;
  disabled?: boolean;
  /** 短按：切换为点按模式（显示录音条，点「完成」保存） */
  onTapMode: () => void;
  onRecorded: (result: RecordingResult) => void;
}

/** 按住超过这个时间算「按住说话」，否则算点按 */
const TAP_THRESHOLD_MS = 300;
/** 按住时手指上滑超过这个距离后松开 = 取消 */
const CANCEL_DISTANCE_PX = 60;

/**
 * 「按住说话」按钮：pointerdown 开始，pointerup 结束并保存；上滑 60 px 松开取消；
 * 短按（300 ms 内抬起）切换为点按模式。键盘按回车 / 空格直接进入点按模式。
 */
export function RecordButton({
  recorder,
  disabled = false,
  onTapMode,
  onRecorded,
}: RecordButtonProps) {
  const pressRef = useRef<{ downAt: number; startY: number } | undefined>(undefined);
  const [holding, setHolding] = useState(false);
  const [cancelIntent, setCancelIntent] = useState(false);
  const recording = recorder.state.status === 'recording';

  const handlePointerDown = (event: PointerEvent<HTMLButtonElement>): void => {
    if (disabled || recording || event.button !== 0) return;
    event.preventDefault();
    // 手指移出按钮仍能收到事件
    event.currentTarget.setPointerCapture(event.pointerId);
    pressRef.current = { downAt: Date.now(), startY: event.clientY };
    setHolding(true);
    setCancelIntent(false);
    void recorder.start();
  };

  const handlePointerMove = (event: PointerEvent<HTMLButtonElement>): void => {
    const press = pressRef.current;
    if (!press) return;
    setCancelIntent(press.startY - event.clientY > CANCEL_DISTANCE_PX);
  };

  const finishPress = (cancelled: boolean): void => {
    const press = pressRef.current;
    pressRef.current = undefined;
    setHolding(false);
    setCancelIntent(false);
    if (!press) return;
    if (Date.now() - press.downAt < TAP_THRESHOLD_MS && !cancelled) {
      onTapMode();
      return;
    }
    if (cancelled) {
      recorder.cancel();
      showToast('已取消录音');
      return;
    }
    void recorder.stop().then((result) => {
      if (result) onRecorded(result);
      else showToast('录音太短，已丢弃');
    });
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>): void => {
    if (disabled || recording || (event.key !== 'Enter' && event.key !== ' ')) return;
    event.preventDefault();
    void recorder.start();
    onTapMode();
  };

  const label = holding
    ? cancelIntent
      ? '松开取消'
      : recording
        ? `${formatDuration(recorder.elapsedMs)} 松开保存，上滑取消`
        : '准备录音…'
    : '按住说话';

  return (
    <button
      type="button"
      aria-label="按住说话"
      disabled={disabled}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={() => finishPress(cancelIntent)}
      onPointerCancel={() => finishPress(true)}
      onKeyDown={handleKeyDown}
      onContextMenu={(event) => event.preventDefault()}
      className={`flex min-h-touch flex-1 touch-none items-center justify-center gap-2 rounded-md px-3 select-none ${holding ? (cancelIntent ? 'bg-danger-soft text-danger' : 'bg-primary text-on-primary') : 'bg-surface-2 text-fg'}`}
    >
      <Icon name="mic" />
      <span className="truncate text-sm">{label}</span>
    </button>
  );
}
