import { useQuery } from '@tanstack/react-query';
import { fetchPushDevices } from '../api';

/** 已开启推送的设备。 */
export function usePushDevices(enabled: boolean) {
  return useQuery({
    queryKey: ['push', 'devices'],
    queryFn: ({ signal }) => fetchPushDevices(signal),
    enabled,
  });
}
