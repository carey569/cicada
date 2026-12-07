import { useQuery } from '@tanstack/react-query';
import { fetchReminder } from '../api';

/** 提醒详情。 */
export function useReminder(reminderId: string) {
  return useQuery({
    queryKey: ['reminders', 'detail', reminderId],
    queryFn: ({ signal }) => fetchReminder(reminderId, signal),
  });
}
