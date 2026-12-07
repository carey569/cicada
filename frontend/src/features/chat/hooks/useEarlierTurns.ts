import { useInfiniteQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { fetchConversationTurns } from '../api';
import type { ChatTurn } from '../model';

export interface UseEarlierTurns {
  turns: ChatTurn[];
  /** 详情接口说还有更早的轮次，或已加载的分页还有下一页 */
  hasMore: boolean;
  isLoading: boolean;
  loadMore: () => void;
}

/** 更早的轮次：会话详情只含最近 30 轮，更早的从第 2 页开始分页取。 */
export function useEarlierTurns(
  conversationId: string | undefined,
  detailHasMore: boolean,
): UseEarlierTurns {
  const [requestedFor, setRequestedFor] = useState<string | undefined>(undefined);
  const requested = conversationId !== undefined && requestedFor === conversationId;
  const query = useInfiniteQuery({
    queryKey: ['conversations', 'turns', conversationId],
    queryFn: ({ pageParam, signal }) =>
      fetchConversationTurns(conversationId ?? '', pageParam, signal),
    initialPageParam: 2,
    getNextPageParam: (last) =>
      last.page * last.pageSize < last.total ? last.page + 1 : undefined,
    enabled: requested,
  });
  // 页码越大越早；页内已按时间升序
  const pages = requested ? (query.data?.pages ?? []) : [];
  const turns = [...pages].reverse().flatMap((page) => page.items);
  return {
    turns,
    hasMore: requested ? query.hasNextPage : detailHasMore,
    isLoading: query.isFetching,
    loadMore: () => {
      if (!requested) setRequestedFor(conversationId);
      else void query.fetchNextPage();
    },
  };
}
