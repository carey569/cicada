import { toUserMessage } from '../../../shared/api/errors';
import { formatShortDateTime } from '../../../shared/lib/format-date';
import { showToast } from '../../../shared/lib/toast';
import { Icon } from '../../../shared/ui/Icon';
import { useAcceptSuggestion } from '../hooks/useAcceptSuggestion';
import type { SuggestedReminder } from '../model';

export interface ReminderSuggestionCardProps {
  recordId: string;
  suggestion: SuggestedReminder;
}

/**
 * 链接、文档、图片里识别出的时间，或置信度不够高的提醒意图，只给建议：
 * 用户点「设为提醒」才创建（共用约定第 10 节第 14 条）。
 */
export function ReminderSuggestionCard({ recordId, suggestion }: ReminderSuggestionCardProps) {
  const create = useAcceptSuggestion(recordId);

  const handleCreate = (): void => {
    create.mutate(suggestion.id, {
      onSuccess: () => showToast('提醒已创建'),
      onError: (err) => showToast(toUserMessage(err), 'error'),
    });
  };

  return (
    <div className="flex items-center gap-2 rounded-md border border-dashed border-border px-3 py-2 text-sm">
      <Icon name="clock" className="size-4 shrink-0 text-muted" />
      <span className="min-w-0 flex-1 truncate">
        {create.isSuccess ? '已设提醒' : '要设个提醒吗？'} {suggestion.title} ·{' '}
        {formatShortDateTime(suggestion.fireAt)}
      </span>
      {!create.isSuccess && (
        <button
          type="button"
          onClick={handleCreate}
          disabled={create.isPending}
          className="min-h-9 shrink-0 rounded-sm px-2 text-primary"
        >
          设为提醒
        </button>
      )}
    </div>
  );
}
