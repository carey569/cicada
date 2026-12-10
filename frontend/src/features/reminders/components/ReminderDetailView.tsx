import { useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { formatDateTime } from '../../../shared/lib/format-date';
import { showToast } from '../../../shared/lib/toast';
import { Button } from '../../../shared/ui/Button';
import { ConfirmDialog } from '../../../shared/ui/ConfirmDialog';
import { Icon } from '../../../shared/ui/Icon';
import { recordPath } from '../../library';
import {
  useCancelReminder,
  useCompleteReminder,
  useSnoozeReminder,
} from '../hooks/useReminderActions';
import { canSnooze, displayTime, isOpen } from '../lib/reminder-actions';
import { describeRrule } from '../lib/rrule-options';
import type { Reminder, SnoozeChoice } from '../model';
import { SnoozeSheet } from './SnoozeSheet';

export interface ReminderDetailViewProps {
  reminder: Reminder;
}

const STATUS_LABELS: Readonly<Record<Reminder['status'], string>> = {
  active: '等待中',
  fired: '已提醒，待处理',
  missed: '已错过',
  done: '已完成',
  cancelled: '已取消',
};

/**
 * 提醒详情（也是推送点开的页面）。iOS 通知没有动作按钮，
 * 所以「完成」「推迟」放在最显眼的位置。
 */
export function ReminderDetailView({ reminder }: ReminderDetailViewProps) {
  const navigate = useNavigate();
  const complete = useCompleteReminder();
  const snooze = useSnoozeReminder();
  const cancel = useCancelReminder();
  const [snoozeOpen, setSnoozeOpen] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const ref = { id: reminder.id, sourceRecordId: reminder.sourceRecordId };
  const open = isOpen(reminder);
  const busy = complete.isPending || snooze.isPending || cancel.isPending;
  const onError = (err: unknown): void => showToast(toUserMessage(err), 'error');

  const handleComplete = (): void => {
    complete.mutate({ reminder: ref }, { onSuccess: () => showToast('已完成'), onError });
  };

  const handleSnooze = (choice: SnoozeChoice): void => {
    snooze.mutate(
      { reminder: ref, choice },
      {
        onSuccess: () => {
          setSnoozeOpen(false);
          showToast('已推迟');
        },
        onError,
      },
    );
  };

  const handleDelete = (): void => {
    cancel.mutate(ref, {
      onSuccess: () => {
        setConfirmOpen(false);
        showToast('提醒已删除');
        void navigate('/reminders', { replace: true });
      },
      onError,
    });
  };

  return (
    <article className="flex flex-col gap-4 px-4 py-6">
      <h2 className="text-2xl font-semibold break-words">{reminder.title}</h2>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
        <dt className="text-muted">状态</dt>
        <dd>{STATUS_LABELS[reminder.status]}</dd>
        <dt className="text-muted">时间</dt>
        <dd>{formatDateTime(displayTime(reminder), reminder.timeZone)}</dd>
        {reminder.snoozeUntil && (
          <>
            <dt className="text-muted">推迟到</dt>
            <dd>{formatDateTime(reminder.snoozeUntil, reminder.timeZone)}</dd>
          </>
        )}
        {reminder.advanceLabel !== undefined && (
          <>
            <dt className="text-muted">提前提醒</dt>
            <dd>
              {reminder.advanceLabel}
              {reminder.nextNoticeAt !== undefined &&
                `（下一次 ${formatDateTime(reminder.nextNoticeAt, reminder.timeZone)}）`}
            </dd>
          </>
        )}
        {reminder.rrule !== undefined && (
          <>
            <dt className="text-muted">重复</dt>
            <dd>
              {reminder.recurrenceLabel ??
                describeRrule(reminder.rrule, reminder.fireAt, reminder.timeZone)}
            </dd>
          </>
        )}
        <dt className="text-muted">来源</dt>
        <dd>
          {reminder.sourceRecordId !== undefined ? (
            <Link to={recordPath(reminder.sourceRecordId)} className="text-primary underline">
              来自记录 #{reminder.sourceRecordId}
            </Link>
          ) : reminder.source === 'chat' ? (
            '来自对话'
          ) : (
            '手动创建'
          )}
        </dd>
      </dl>
      {reminder.note !== undefined && (
        <p className="rounded-md bg-surface-2 p-3 whitespace-pre-wrap">{reminder.note}</p>
      )}

      {open && (
        <div className="flex flex-col gap-2">
          <Button variant="primary" size="lg" onClick={handleComplete} disabled={busy}>
            <Icon name="check" />
            完成
          </Button>
          {canSnooze(reminder) && (
            <Button size="lg" onClick={() => setSnoozeOpen(true)} disabled={busy}>
              <Icon name="clock" />
              推迟
            </Button>
          )}
        </div>
      )}

      <div className="flex gap-2">
        {open && (
          <Link
            to={`/reminders/${encodeURIComponent(reminder.id)}/edit`}
            className="flex min-h-touch flex-1 items-center justify-center gap-1 rounded-md bg-surface-2"
          >
            <Icon name="edit" className="size-4" />
            编辑
          </Link>
        )}
        {/* 后端只能取消未完成的提醒（已完成、已取消的保留为历史） */}
        {open && (
          <Button variant="danger" className="flex-1" onClick={() => setConfirmOpen(true)}>
            <Icon name="trash" className="size-4" />
            删除
          </Button>
        )}
      </div>

      <SnoozeSheet
        open={snoozeOpen}
        timeZone={reminder.timeZone}
        isBusy={snooze.isPending}
        onSelect={handleSnooze}
        onClose={() => setSnoozeOpen(false)}
      />
      <ConfirmDialog
        open={confirmOpen}
        title="删除这个提醒？"
        message={reminder.rrule === undefined ? undefined : '整个重复系列都会结束。'}
        confirmLabel="删除"
        danger
        busy={cancel.isPending}
        onConfirm={handleDelete}
        onCancel={() => setConfirmOpen(false)}
      />
    </article>
  );
}
