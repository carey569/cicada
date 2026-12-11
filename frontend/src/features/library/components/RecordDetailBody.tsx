import { Link } from 'react-router';
import { ERROR_MESSAGES, toUserMessage } from '../../../shared/api/errors';
import { formatDateTime, formatShortDateTime } from '../../../shared/lib/format-date';
import { showToast } from '../../../shared/lib/toast';
import { Button } from '../../../shared/ui/Button';
import { Icon } from '../../../shared/ui/Icon';
import { useMoreContent } from '../hooks/useMoreContent';
import {
  useAcceptRecordSuggestion,
  useRetryRecordDetail,
  useUpdateRecord,
} from '../hooks/useRecordMutations';
import { askAboutRecordPath } from '../lib/ask-about-record';
import {
  RECORD_KIND_LABELS,
  RECORD_STATUS_LABELS,
  WARNING_MESSAGES,
  albumPath,
  canRetry,
  type RecordDetail,
} from '../model';
import { RecordContentView } from './RecordContentView';
import { RecordSuggestions, notifyAcceptResult } from './RecordSuggestions';
import { TagEditor } from './TagEditor';
import { TitleEditor } from './TitleEditor';

export interface RecordDetailBodyProps {
  record: RecordDetail;
}

/** 记录详情的正文部分。 */
export function RecordDetailBody({ record }: RecordDetailBodyProps) {
  const update = useUpdateRecord(record.id);
  const retry = useRetryRecordDetail(record.id);
  const more = useMoreContent(record.id, record.contentNextOffset);
  const accept = useAcceptRecordSuggestion(record.id);

  const handleSave = (patch: { title?: string; tags?: string[] }): void => {
    update.mutate(patch, { onError: (err) => showToast(toUserMessage(err), 'error') });
  };

  const handleRetry = (): void => {
    retry.mutate(undefined, {
      onSuccess: () => showToast('已重新开始处理'),
      onError: (err) => showToast(toUserMessage(err), 'error'),
    });
  };

  return (
    <article className="flex flex-col gap-4 px-4 py-4">
      <TitleEditor
        title={record.title}
        isSaving={update.isPending}
        onSave={(title) => handleSave({ title })}
      />
      <p className="text-sm text-muted">
        {RECORD_KIND_LABELS[record.kind]} · {formatDateTime(record.capturedAt)} ·{' '}
        {RECORD_STATUS_LABELS[record.status]}
      </p>
      {(record.takenAt !== undefined || record.album !== undefined) && (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
          {record.takenAt !== undefined && <span>拍摄于 {formatDateTime(record.takenAt)}</span>}
          {record.album !== undefined && (
            <Link to={albumPath(record.album.id)} className="flex items-center gap-1 text-primary">
              <Icon name="image" className="size-4" />
              相册：{record.album.title}
            </Link>
          )}
        </p>
      )}
      <TagEditor
        tags={record.tags}
        isSaving={update.isPending}
        onSave={(tags) => handleSave({ tags })}
      />

      {record.status === 'failed' && (
        <div role="alert" className="rounded-md bg-danger-soft p-3 text-sm text-danger">
          处理失败：
          {record.error ? (ERROR_MESSAGES[record.error.code] ?? record.error.message) : '原因未知'}
        </div>
      )}
      {record.warnings.map((warning) => (
        <p key={warning} className="rounded-md bg-warning-soft p-3 text-sm text-warning">
          {WARNING_MESSAGES[warning] ?? warning}
        </p>
      ))}
      {canRetry(record) && (
        <Button onClick={handleRetry} disabled={retry.isPending} className="self-start">
          <Icon name="retry" className="size-4" />
          重试
        </Button>
      )}

      {record.summary !== undefined && record.summary !== '' && (
        <section aria-labelledby="summary-heading">
          <h3 id="summary-heading" className="mb-1 text-sm font-semibold text-muted">
            摘要
          </h3>
          <p className="whitespace-pre-wrap">{record.summary}</p>
        </section>
      )}

      <section aria-labelledby="content-heading">
        <h3 id="content-heading" className="mb-1 text-sm font-semibold text-muted">
          原文
        </h3>
        <RecordContentView
          record={record}
          extraContent={more.extra}
          hasMoreContent={more.nextOffset !== undefined}
          isLoadingMore={more.isLoading}
          onLoadMore={more.loadMore}
        />
      </section>

      {record.createdReminders.length > 0 && (
        <section aria-labelledby="reminders-heading">
          <h3 id="reminders-heading" className="mb-1 text-sm font-semibold text-muted">
            由此创建的提醒
          </h3>
          <ul className="flex flex-col gap-1">
            {record.createdReminders.map((reminder) => (
              <li key={reminder.id}>
                <Link
                  to={`/reminders/${encodeURIComponent(reminder.id)}`}
                  className={`flex items-center gap-2 rounded-md bg-surface-2 px-3 py-2 ${reminder.cancelled ? 'line-through opacity-60' : ''}`}
                >
                  <Icon name="clock" className="size-4" />
                  <span className="flex-1">{reminder.title}</span>
                  {reminder.nextFireAt && (
                    <span className="text-sm text-muted">
                      {formatShortDateTime(reminder.nextFireAt)}
                    </span>
                  )}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}

      <RecordSuggestions
        suggestions={record.suggestions}
        isAccepting={accept.isPending}
        onAccept={(suggestionId) =>
          accept.mutate(suggestionId, {
            onSuccess: () => notifyAcceptResult(undefined),
            onError: (err) => notifyAcceptResult(err),
          })
        }
      />

      <Link
        to={askAboutRecordPath(record.id)}
        className="flex min-h-touch items-center justify-center gap-2 rounded-md bg-primary-soft text-primary"
      >
        <Icon name="chat" className="size-5" />
        就这条记录提问
      </Link>
    </article>
  );
}
