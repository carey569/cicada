import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchSyncDevices, revokeSyncDevice } from '../api';

const SYNC_DEVICES_KEY = ['devices', 'list'] as const;

/** 同步照片的设备。 */
export function useSyncDevices() {
  return useQuery({
    queryKey: SYNC_DEVICES_KEY,
    queryFn: ({ signal }) => fetchSyncDevices(signal),
  });
}

/** 撤销一台设备。 */
export function useRevokeSyncDevice() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: revokeSyncDevice,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: SYNC_DEVICES_KEY }),
  });
}
