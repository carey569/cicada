import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { retryRecord } from '../api';

/** 处理失败的记录重试（POST /records/{id}/retry）。 */
export function useRetryRecord() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (recordId: string) => retryRecord(recordId),
    onSuccess: async (_entry, recordId) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['records', 'list'] }),
        queryClient.invalidateQueries({ queryKey: ['records', 'detail', recordId] }),
      ]);
    },
    onError: (err) => showToast(toUserMessage(err), 'error'),
  });
}
