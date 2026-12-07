import { useInfiniteQuery } from '@tanstack/react-query';
import { fetchConversations } from '../api';

/** 会话列表（历史抽屉），分页加载。 */
export function useConversationList(enabled: boolean) {
  const query = useInfiniteQuery({
    queryKey: ['conversations', 'list'],
    queryFn: ({ pageParam, signal }) => fetchConversations(pageParam, signal),
    initialPageParam: 1,
    getNextPageParam: (last) =>
      last.page * last.pageSize < last.total ? last.page + 1 : undefined,
    enabled,
  });
  return {
    conversations: query.data?.pages.flatMap((page) => page.items) ?? [],
    isPending: query.isPending,
    error: query.error,
    refetch: () => void query.refetch(),
    hasNextPage: query.hasNextPage,
    isFetchingNextPage: query.isFetchingNextPage,
    fetchNextPage: () => void query.fetchNextPage(),
  };
}
