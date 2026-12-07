import { useQuery } from '@tanstack/react-query';
import { fetchUsageStats } from '../api';

const FIVE_MINUTES = 5 * 60 * 1000;

/** 某月的模型用量与花费。 */
export function useUsageStats(month: string) {
  return useQuery({
    queryKey: ['usage', 'monthly', month],
    queryFn: ({ signal }) => fetchUsageStats(month, signal),
    staleTime: FIVE_MINUTES,
  });
}
