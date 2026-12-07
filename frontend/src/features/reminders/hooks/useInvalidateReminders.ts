import { useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';

/**
 * 提醒变更后让查询失效：['reminders'] 前缀；
 * 有来源记录时再加上该记录的详情和记录列表（记录上显示「已设提醒」）。
 */
export function useInvalidateReminders(): (ref?: {
  sourceRecordId?: string | undefined;
}) => Promise<void> {
  const queryClient = useQueryClient();
  return useCallback(
    async (ref?: { sourceRecordId?: string | undefined }) => {
      const tasks = [queryClient.invalidateQueries({ queryKey: ['reminders'] })];
      if (ref?.sourceRecordId !== undefined) {
        tasks.push(
          queryClient.invalidateQueries({ queryKey: ['records', 'detail', ref.sourceRecordId] }),
          queryClient.invalidateQueries({ queryKey: ['records', 'list'] }),
        );
      }
      await Promise.all(tasks);
    },
    [queryClient],
  );
}
