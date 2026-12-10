import { useMutation, useQueryClient } from '@tanstack/react-query';
import { resolveApproval } from '../api';

export interface ResolveApprovalInput {
  turnId: string;
  callId: string;
  allow: boolean;
}

/**
 * 回应一条确认（允许 / 不允许）。之后刷新会话详情：刷新页面后显示的确认卡片会随之消失；
 * 正在接收流时，结果由 approval_end 事件带回。
 */
export function useResolveApproval(conversationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ turnId, callId, allow }: ResolveApprovalInput) =>
      resolveApproval(conversationId, turnId, callId, allow),
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: ['conversations', 'detail', conversationId] }),
  });
}
