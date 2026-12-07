import { useMutation, useQueryClient } from '@tanstack/react-query';
import { acceptReminderSuggestion } from '../api';

/** 采纳一条提醒建议：后端创建提醒并把建议标为已采纳。 */
export function useAcceptSuggestion(recordId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (suggestionId: string) => acceptReminderSuggestion(recordId, suggestionId),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['records', 'list'] }),
        queryClient.invalidateQueries({ queryKey: ['records', 'detail', recordId] }),
        queryClient.invalidateQueries({ queryKey: ['reminders'] }),
      ]);
    },
  });
}
