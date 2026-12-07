import { useInfiniteQuery } from '@tanstack/react-query';
import { processingRefetchInterval } from '../../library';
import { fetchRecentRecords } from '../api';
import { groupByDay } from '../lib/group-timeline';
import type { TimelineDay, TimelineEntry, TimelinePage } from '../model';

function allEntries(pages: readonly TimelinePage[] | undefined): TimelineEntry[] {
  return pages?.flatMap((page) => page.entries) ?? [];
}

/** 时间线的刷新间隔：有处理中的记录时 3 秒，否则不刷新。 */
export function timelineRefetchInterval(
  pages: readonly TimelinePage[] | undefined,
): number | false {
  return processingRefetchInterval(allEntries(pages));
}

export interface UseCaptureTimeline {
  days: TimelineDay[];
  isEmpty: boolean;
  isPending: boolean;
  error: unknown;
  refetch: () => void;
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  fetchNextPage: () => void;
}

/** 「记」页的最近记录时间线，按天分组；有处理中的记录且页面可见时每 3 秒刷新。 */
export function useCaptureTimeline(): UseCaptureTimeline {
  const query = useInfiniteQuery({
    queryKey: ['records', 'list', { view: 'timeline' }],
    queryFn: ({ pageParam, signal }) => fetchRecentRecords(pageParam, signal),
    initialPageParam: 1,
    getNextPageParam: (last) =>
      last.page * last.pageSize < last.total ? last.page + 1 : undefined,
    refetchInterval: (q) => timelineRefetchInterval(q.state.data?.pages),
  });
  const entries = allEntries(query.data?.pages);
  return {
    days: groupByDay(entries),
    isEmpty: entries.length === 0,
    isPending: query.isPending,
    error: query.error,
    refetch: () => void query.refetch(),
    hasNextPage: query.hasNextPage,
    isFetchingNextPage: query.isFetchingNextPage,
    fetchNextPage: () => void query.fetchNextPage(),
  };
}
