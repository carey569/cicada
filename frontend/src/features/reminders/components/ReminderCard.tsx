import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { formatShortDateTime } from '../../../shared/lib/format-date';
import { Icon } from '../../../shared/ui/Icon';
import { reminderPath } from '../model';

export interface ReminderCardProps {
  reminderId: string;
  title: string;
  nextFireAt: Date | undefined;
  rrule?: string | undefined;
  /** 卡片右侧的操作（如「撤销」） */
  action?: ReactNode;
  /** 已撤销 / 已取消时划掉 */
  cancelled?: boolean;
}

/** 「⏰ 已设提醒 明天 09:00」卡片：对话回答下方、「记」页记录下方都用它。 */
export function ReminderCard({
  reminderId,
  title,
  nextFireAt,
  rrule,
  action,
  cancelled = false,
}: ReminderCardProps) {
  return (
    <div className="flex items-center gap-2 rounded-md border border-border bg-surface px-3 py-2">
      <Link
        to={reminderPath(reminderId)}
        className={`flex min-w-0 flex-1 items-center gap-2 ${cancelled ? 'line-through opacity-60' : ''}`}
      >
        <Icon
          name={rrule === undefined ? 'clock' : 'repeat'}
          className="size-4 shrink-0 text-primary"
        />
        <span className="shrink-0 text-sm text-primary">
          {cancelled ? '已撤销' : '已设提醒'}
          {nextFireAt && !cancelled && ` ${formatShortDateTime(nextFireAt)}`}
        </span>
        <span className="min-w-0 truncate text-sm">{title}</span>
      </Link>
      {action}
    </div>
  );
}
