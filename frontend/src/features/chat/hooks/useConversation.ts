import { useQuery } from '@tanstack/react-query';
import { fetchConversation } from '../api';

const RUNNING_REFETCH_MS = 3000;

/**
 * 会话详情（最近 30 轮）。有轮次还在生成（例如流中断后服务端在后台继续）、
 * 且本页没有在接收流时，每 3 秒刷新，生成完立即停止。
 */
export function useConversation(conversationId: string | undefined, isStreaming: boolean) {
  return useQuery({
    queryKey: ['conversations', 'detail', conversationId],
    queryFn: ({ signal }) => fetchConversation(conversationId ?? '', signal),
    enabled: conversationId !== undefined,
    refetchInterval: (query) =>
      !isStreaming && query.state.data?.turns.some((turn) => turn.status === 'running') === true
        ? RUNNING_REFETCH_MS
        : false,
  });
}
