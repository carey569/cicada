import { useQuery } from '@tanstack/react-query';
import { fetchRecord } from '../api';
import { processingRefetchInterval } from '../lib/processing';

/** 记录详情；处理中时每 3 秒刷新，处理完停止。 */
export function useRecord(recordId: string) {
  return useQuery({
    queryKey: ['records', 'detail', recordId],
    queryFn: ({ signal }) => fetchRecord(recordId, signal),
    refetchInterval: (query) =>
      processingRefetchInterval(query.state.data ? [query.state.data] : []),
  });
}
