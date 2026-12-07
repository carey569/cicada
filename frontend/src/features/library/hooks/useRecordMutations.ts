import { useMutation, useQueryClient } from '@tanstack/react-query';
import { acceptSuggestion, deleteRecord, retryRecord, updateRecord } from '../api';

/** 修改标题、标签。 */
export function useUpdateRecord(recordId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (patch: { title?: string; tags?: string[] }) => updateRecord(recordId, patch),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['records', 'detail', recordId] }),
        queryClient.invalidateQueries({ queryKey: ['records', 'list'] }),
      ]);
    },
  });
}

/** 删除记录（软删除）。 */
export function useDeleteRecord(recordId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => deleteRecord(recordId),
    onSuccess: async () => {
      queryClient.removeQueries({ queryKey: ['records', 'detail', recordId] });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['records', 'list'] }),
        queryClient.invalidateQueries({ queryKey: ['reminders'] }),
      ]);
    },
  });
}

/** 加工失败后重试。 */
export function useRetryRecordDetail(recordId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => retryRecord(recordId),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['records', 'detail', recordId] }),
        queryClient.invalidateQueries({ queryKey: ['records', 'list'] }),
      ]);
    },
  });
}

/** 把识别出的提醒建议设为提醒（后端创建提醒并把建议标为已采纳）。 */
export function useAcceptRecordSuggestion(recordId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (suggestionId: string) => acceptSuggestion(recordId, suggestionId),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['records', 'detail', recordId] }),
        queryClient.invalidateQueries({ queryKey: ['records', 'list'] }),
        queryClient.invalidateQueries({ queryKey: ['reminders'] }),
      ]);
    },
  });
}
