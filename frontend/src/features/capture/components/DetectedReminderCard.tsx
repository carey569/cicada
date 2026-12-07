import { toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { ReminderCard, useCancelReminder } from '../../reminders';
import type { DetectedReminder } from '../model';

export interface DetectedReminderCardProps {
  recordId: string;
  reminder: DetectedReminder;
}

/** 记录加工时识别出并创建的提醒：「⏰ 已设提醒 明天 09:00 [撤销]」 */
export function DetectedReminderCard({ recordId, reminder }: DetectedReminderCardProps) {
  const cancel = useCancelReminder();
  const cancelled = reminder.cancelled || cancel.isSuccess;

  const handleUndo = (): void => {
    cancel.mutate(
      { id: reminder.id, sourceRecordId: recordId },
      {
        onSuccess: () => showToast('已撤销提醒'),
        onError: (err) => showToast(toUserMessage(err), 'error'),
      },
    );
  };

  return (
    <ReminderCard
      reminderId={reminder.id}
      title={reminder.title}
      nextFireAt={reminder.nextFireAt}
      cancelled={cancelled}
      action={
        !cancelled && (
          <button
            type="button"
            onClick={handleUndo}
            disabled={cancel.isPending}
            className="min-h-9 shrink-0 rounded-sm px-2 text-sm text-primary"
          >
            撤销
          </button>
        )
      }
    />
  );
}
