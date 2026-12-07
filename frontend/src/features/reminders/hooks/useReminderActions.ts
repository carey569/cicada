import { useMutation, useQueryClient } from '@tanstack/react-query';
import { completeReminder, deleteReminder, snoozeReminder } from '../api';
import type { ReminderRef, SnoozeChoice } from '../model';
import { useInvalidateReminders } from './useInvalidateReminders';

/** 完成一个提醒（fireId 只在处理某一次触发时传）。 */
export function useCompleteReminder() {
  const invalidate = useInvalidateReminders();
  return useMutation({
    mutationFn: (args: { reminder: ReminderRef; fireId?: string }) =>
      completeReminder(args.reminder.id, args.fireId),
    onSuccess: (_data, args) => invalidate(args.reminder),
  });
}

/** 推迟一个提醒。 */
export function useSnoozeReminder() {
  const invalidate = useInvalidateReminders();
  return useMutation({
    mutationFn: (args: { reminder: ReminderRef; choice: SnoozeChoice; fireId?: string }) =>
      snoozeReminder(args.reminder.id, args.choice, args.fireId),
    onSuccess: (_data, args) => invalidate(args.reminder),
  });
}

/** 取消（删除）一个提醒；「记」页撤销识别出的提醒也用它。 */
export function useCancelReminder() {
  const invalidate = useInvalidateReminders();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (reminder: ReminderRef) => deleteReminder(reminder.id),
    onSuccess: async (_data, reminder) => {
      await Promise.all([
        invalidate(reminder),
        queryClient.invalidateQueries({ queryKey: ['records', 'list'] }),
      ]);
    },
  });
}
