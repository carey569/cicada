import { Link } from 'react-router';
import { ERROR_MESSAGES } from '../../../shared/api/errors';
import { formatTime } from '../../../shared/lib/format-date';
import { Button } from '../../../shared/ui/Button';
import { Icon } from '../../../shared/ui/Icon';
import { RECORD_KIND_ICONS, RECORD_KIND_LABELS, isProcessing, recordPath } from '../../library';
import type { TimelineEntry } from '../model';
import { DetectedReminderCard } from './DetectedReminderCard';
import { ReminderSuggestionCard } from './ReminderSuggestionCard';

export interface TimelineItemProps {
  entry: TimelineEntry;
  isRetrying: boolean;
  onRetry: (recordId: string) => void;
}

function failureText(entry: TimelineEntry): string {
  const reason =
    entry.errorCode === undefined
      ? undefined
      : (ERROR_MESSAGES[entry.errorCode] ?? entry.errorMessage);
  return reason === undefined ? '处理失败' : `处理失败：${reason}`;
}

/** 时间线上的一条服务端记录：类型图标、时间、标题、状态，以及识别出的提醒。 */
export function TimelineItem({ entry, isRetrying, onRetry }: TimelineItemProps) {
  const processing = isProcessing(entry.status);
  const failed = entry.status === 'failed';
  return (
    <li className="flex flex-col gap-2 border-b border-border px-4 py-3">
      <div className="flex items-start gap-3">
        <Link to={recordPath(entry.id)} className="flex min-w-0 flex-1 items-start gap-3">
          <Icon
            name={failed ? 'alert' : RECORD_KIND_ICONS[entry.kind]}
            className={`mt-0.5 size-5 shrink-0 ${failed ? 'text-danger' : 'text-muted'}`}
          />
          <div className="min-w-0 flex-1">
            <p className="flex items-center gap-2 text-sm text-muted">
              <time dateTime={entry.capturedAt.toISOString()}>{formatTime(entry.capturedAt)}</time>
              <span>{RECORD_KIND_LABELS[entry.kind]}</span>
            </p>
            <p className="truncate">{entry.title}</p>
            {processing && <p className="text-sm text-muted">处理中…</p>}
            {failed && <p className="text-sm text-danger">{failureText(entry)}</p>}
          </div>
        </Link>
        {failed && entry.retryable && (
          <Button size="sm" onClick={() => onRetry(entry.id)} disabled={isRetrying}>
            重试
          </Button>
        )}
      </div>
      {entry.reminders.map((reminder) => (
        <DetectedReminderCard key={reminder.id} recordId={entry.id} reminder={reminder} />
      ))}
      {entry.suggestions.map((suggestion) => (
        <ReminderSuggestionCard key={suggestion.id} recordId={entry.id} suggestion={suggestion} />
      ))}
    </li>
  );
}
