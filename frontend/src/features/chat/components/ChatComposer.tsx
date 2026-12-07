import type { FormEvent, KeyboardEvent } from 'react';
import { prefersKeyboardSubmit } from '../../../shared/lib/platform';
import { Button } from '../../../shared/ui/Button';
import { Icon } from '../../../shared/ui/Icon';

const MAX_ROWS = 6;

export interface ChatComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onStop: () => void;
  isStreaming: boolean;
}

/** 问答输入栏：桌面端回车发送、Shift + Enter 换行；移动端点「发送」。生成中「发送」变成「停止」。 */
export function ChatComposer({ value, onChange, onSend, onStop, isStreaming }: ChatComposerProps) {
  // 随内容增高：支持 field-sizing 的浏览器按内容自动撑开，其它浏览器按行数估算
  const rows = Math.min(MAX_ROWS, Math.max(1, value.split('\n').length));

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
    if (!prefersKeyboardSubmit()) return;
    event.preventDefault();
    if (!isStreaming) onSend();
  };

  const handleSubmit = (event: FormEvent): void => {
    event.preventDefault();
    if (isStreaming) onStop();
    else onSend();
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="flex items-end gap-2 border-t border-border bg-bg px-3 py-2"
    >
      <label htmlFor="chat-input" className="sr-only">
        问题
      </label>
      <textarea
        id="chat-input"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="问点什么…"
        rows={rows}
        enterKeyHint="send"
        className="field-sizing-content max-h-40 min-h-touch flex-1 resize-none overflow-y-auto rounded-md border border-border bg-surface px-3 py-2"
      />
      {isStreaming ? (
        <Button type="submit" variant="danger" size="icon" aria-label="停止生成">
          <Icon name="stop" />
        </Button>
      ) : (
        <Button
          type="submit"
          variant="primary"
          size="icon"
          aria-label="发送"
          disabled={value.trim() === ''}
        >
          <Icon name="send" />
        </Button>
      )}
    </form>
  );
}
