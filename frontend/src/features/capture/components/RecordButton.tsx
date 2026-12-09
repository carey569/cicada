import { Icon } from '../../../shared/ui/Icon';

export interface RecordButtonProps {
  disabled?: boolean;
  onStart: () => void;
}

/**
 * 「点击录音」按钮：点一下开始录音，之后由录音条上的「完成」保存、「取消」丢弃。
 *
 * 不用「按住说话」：iOS 主屏幕网页 App 里，麦克风权限弹框和系统的长按手势都会打断按压
 * （pointercancel），按住的交互做不稳。
 */
export function RecordButton({ disabled = false, onStart }: RecordButtonProps) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onStart}
      className="flex min-h-touch flex-1 items-center justify-center gap-2 rounded-md bg-surface-2 px-3 text-fg select-none disabled:cursor-not-allowed disabled:opacity-50"
    >
      <Icon name="mic" />
      <span className="truncate text-sm">点击录音</span>
    </button>
  );
}
