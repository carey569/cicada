import { QueryClient } from '@tanstack/react-query';
import { isAbortError, isClientSideError } from '../shared/api/errors';

/** 全局 QueryClient：staleTime 30 秒，窗口重新聚焦时刷新，失败重试 1 次（4xx 和用户取消不重试）。 */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: true,
        retry: (failureCount, error) =>
          failureCount < 1 && !isClientSideError(error) && !isAbortError(error),
      },
      mutations: { retry: false },
    },
  });
}
