import { useEffect, useRef } from 'react';
import { useSearchParams } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import type { Reminder } from '../model';
import { useCompleteReminder, useSnoozeReminder } from './useReminderActions';

/**
 * 通知按钮在 Service Worker 里执行失败（未登录、网络错误）时，SW 会打开
 * /reminders/{id}?pendingAction=complete|snooze-10m&fireId=…，由页面补做同一个请求。
 * 完成和推迟按 fireId 幂等，重复执行不会推迟两次。
 */
export function usePendingNotificationAction(reminder: Reminder | undefined): void {
  const [params, setParams] = useSearchParams();
  const complete = useCompleteReminder();
  const snooze = useSnoozeReminder();
  const handledRef = useRef(false);
  const action = params.get('pendingAction');
  const fireId = params.get('fireId') ?? undefined;

  useEffect(() => {
    if (!reminder || action === null || handledRef.current) return;
    handledRef.current = true;
    const clearParams = (): void =>
      setParams(
        (previous) => {
          const next = new URLSearchParams(previous);
          next.delete('pendingAction');
          next.delete('fireId');
          return next;
        },
        { replace: true },
      );
    const ref = { id: reminder.id, sourceRecordId: reminder.sourceRecordId };
    const onError = (err: unknown): void => showToast(toUserMessage(err), 'error');
    if (action === 'complete') {
      complete.mutate(
        { reminder: ref, fireId },
        { onSuccess: () => showToast('已完成'), onError, onSettled: clearParams },
      );
    } else if (action === 'snooze-10m') {
      snooze.mutate(
        { reminder: ref, choice: { option: '10m' }, fireId },
        { onSuccess: () => showToast('已推迟 10 分钟'), onError, onSettled: clearParams },
      );
    } else {
      clearParams();
    }
  }, [reminder, action, fireId, complete, snooze, setParams]);
}
