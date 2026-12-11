import { useInfiniteQuery } from '@tanstack/react-query';
import { fetchAlbums } from '../api';
import type { AlbumSummary } from '../model';

/** 整理任务进行中时，每隔这么久刷新一次列表。 */
export const ORGANIZING_REFETCH_MS = 4000;

export interface UseAlbumList {
  albums: AlbumSummary[];
  total: number;
  organizing: boolean;
  isPending: boolean;
  error: unknown;
  refetch: () => void;
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  fetchNextPage: () => void;
}

/** 相册列表：分页加载；整理任务进行中时定时刷新，整理完自动显示新相册。 */
export function useAlbumList(): UseAlbumList {
  const query = useInfiniteQuery({
    queryKey: ['albums', 'list'],
    queryFn: ({ pageParam, signal }) => fetchAlbums(pageParam, signal),
    initialPageParam: 1,
    getNextPageParam: (last) =>
      last.page * last.pageSize < last.total ? last.page + 1 : undefined,
    refetchInterval: (q) =>
      q.state.data?.pages[0]?.organizing === true ? ORGANIZING_REFETCH_MS : false,
  });
  const pages = query.data?.pages ?? [];
  return {
    albums: pages.flatMap((page) => page.items),
    total: pages[0]?.total ?? 0,
    organizing: pages[0]?.organizing ?? false,
    isPending: query.isPending,
    error: query.error,
    refetch: () => void query.refetch(),
    hasNextPage: query.hasNextPage,
    isFetchingNextPage: query.isFetchingNextPage,
    fetchNextPage: () => void query.fetchNextPage(),
  };
}
