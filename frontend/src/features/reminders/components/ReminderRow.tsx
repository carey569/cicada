import { Link } from 'react-router';
import { formatShortDateTime } from '../../../shared/lib/format-date';
import { Button } from '../../../shared/ui/Button';
import { Icon, type IconName } from '../../../shared/ui/Icon';
import { displayTime } from '../lib/reminder-actions';
import { describeRrule } from '../lib/rrule-options';
import { reminderPath, type Reminder } from '../model';

export interface ReminderRowProps {
  reminder: Reminder;
  /** 待处理 / 已错过的行显示「✓」和「推迟」 */
  showActions?: boolean;
  isBusy?: boolean;
  onComplete?: (reminder: Reminder) => void;
  onSnooze?: (reminder: Reminder) => void;
}

function rowIcon(reminder: Reminder): IconName {
  if (reminder.status === 'fired') return 'bell';
  if (reminder.status === 'missed') return 'alert';
  if (reminder.rrule !== undefined) return 'repeat';
  return 'clock';
}

/** 提醒列表的一行。 */
export function ReminderRow({
  reminder,
  showActions = false,
  isBusy = false,
  onComplete,
  onSnooze,
}: ReminderRowProps) {
  const time = displayTime(reminder);
  const recurrence =
    reminder.rrule === undefined
      ? undefined
      : (reminder.recurrenceLabel ??
        describeRrule(reminder.rrule, reminder.fireAt, reminder.timeZone));
  const done = reminder.status === 'done' || reminder.status === 'cancelled';
  return (
    <li className="flex items-center gap-2 border-b border-border px-4 py-2">
      <Link
        to={reminderPath(reminder.id)}
        className="flex min-h-touch min-w-0 flex-1 items-center gap-3"
      >
        <Icon name={rowIcon(reminder)} className="size-5 shrink-0 text-muted" />
        <div className="min-w-0 flex-1">
          <p className={`truncate ${done ? 'text-muted line-through' : ''}`}>{reminder.title}</p>
          <p className="truncate text-sm text-muted">
            {recurrence !== undefined && `${recurrence} · 下次 `}
            {formatShortDateTime(time, undefined, reminder.timeZone)}
            {!done && reminder.advanceLabel !== undefined && ` · ${reminder.advanceLabel}`}
            {reminder.status === 'cancelled' && ' · 已取消'}
          </p>
        </div>
      </Link>
      {showActions && (
        <div className="flex shrink-0 gap-1">
          <Button
            variant="secondary"
            size="icon"
            disabled={isBusy}
            onClick={() => onComplete?.(reminder)}
            aria-label={`完成：${reminder.title}`}
          >
            <Icon name="check" />
          </Button>
          <Button
            variant="secondary"
            size="sm"
            disabled={isBusy}
            onClick={() => onSnooze?.(reminder)}
          >
            推迟
          </Button>
        </div>
      )}
    </li>
  );
}
