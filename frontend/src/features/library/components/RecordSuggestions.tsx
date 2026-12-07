import { toUserMessage } from '../../../shared/api/errors';
import { formatShortDateTime } from '../../../shared/lib/format-date';
import { showToast } from '../../../shared/lib/toast';
import { Icon } from '../../../shared/ui/Icon';
import type { ReminderSuggestion } from '../model';

export interface RecordSuggestionsProps {
  suggestions: ReminderSuggestion[];
  isAccepting: boolean;
  onAccept: (suggestionId: string) => void;
}

/**
 * 记录里识别出、还没设为提醒的建议（链接、文档、图片里的时间，或置信度不够高的提醒意图）。
 * 已采纳的建议会出现在「由此创建的提醒」里，这里不再显示。
 */
export function RecordSuggestions({ suggestions, isAccepting, onAccept }: RecordSuggestionsProps) {
  const pending = suggestions.filter((suggestion) => !suggestion.accepted);
  if (pending.length === 0) return null;
  return (
    <section aria-labelledby="suggestions-heading">
      <h3 id="suggestions-heading" className="mb-1 text-sm font-semibold text-muted">
        识别出的提醒建议
      </h3>
      <ul className="flex flex-col gap-1">
        {pending.map((suggestion) => (
          <li
            key={suggestion.id}
            className="flex items-center gap-2 rounded-md border border-dashed border-border px-3 py-2 text-sm"
          >
            <Icon name="clock" className="size-4 shrink-0 text-muted" />
            <span className="min-w-0 flex-1 truncate">
              {suggestion.title} · {formatShortDateTime(suggestion.fireAt)}
            </span>
            <button
              type="button"
              onClick={() => onAccept(suggestion.id)}
              disabled={isAccepting}
              className="min-h-9 shrink-0 rounded-sm px-2 text-primary"
            >
              设为提醒
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** 采纳失败时的提示（供页面在 mutation 回调里使用）。 */
export function notifyAcceptResult(error: unknown): void {
  if (error === undefined) showToast('提醒已创建');
  else showToast(toUserMessage(error), 'error');
}
