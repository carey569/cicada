import { useInfiniteQuery } from '@tanstack/react-query';
import { searchRecords } from '../api';
import { processingRefetchInterval } from '../lib/processing';
import type { RecordFilters, RecordItem } from '../model';

export interface UseRecordSearch {
  records: RecordItem[];
  total: number;
  degraded: string[];
  isPending: boolean;
  error: unknown;
  refetch: () => void;
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  fetchNextPage: () => void;
}

/** 库列表：按 page 分页加载（pageSize 20）；有处理中的记录时每 3 秒刷新。 */
export function useRecordSearch(filters: RecordFilters): UseRecordSearch {
  const query = useInfiniteQuery({
    queryKey: ['records', 'list', filters],
    queryFn: ({ pageParam, signal }) => searchRecords(filters, pageParam, signal),
    initialPageParam: 1,
    getNextPageParam: (last) =>
      last.page * last.pageSize < last.total ? last.page + 1 : undefined,
    refetchInterval: (q) =>
      processingRefetchInterval(q.state.data?.pages.flatMap((page) => page.items) ?? []),
  });
  const pages = query.data?.pages ?? [];
  return {
    records: pages.flatMap((page) => page.items),
    total: pages[0]?.total ?? 0,
    degraded: pages[0]?.degraded ?? [],
    isPending: query.isPending,
    error: query.error,
    refetch: () => void query.refetch(),
    hasNextPage: query.hasNextPage,
    isFetchingNextPage: query.isFetchingNextPage,
    fetchNextPage: () => void query.fetchNextPage(),
  };
}
