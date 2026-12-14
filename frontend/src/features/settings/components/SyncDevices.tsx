import { toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Loading } from '../../../shared/ui/Loading';
import { useRevokeSyncDevice, useSyncDevices } from '../hooks/useSyncDevices';
import { SyncDeviceList } from './SyncDeviceList';

/** 「我」页的相册同步设备一节。 */
export function SyncDevices() {
  const devices = useSyncDevices();
  const revoke = useRevokeSyncDevice();

  if (devices.isPending) return <Loading />;
  if (devices.isError) {
    return <ErrorState error={devices.error} onRetry={() => void devices.refetch()} />;
  }
  return (
    <SyncDeviceList
      devices={devices.data}
      isRevoking={revoke.isPending}
      onRevoke={(id) =>
        revoke.mutate(id, {
          onSuccess: () => showToast('已撤销'),
          onError: (err) => showToast(toUserMessage(err), 'error'),
        })
      }
    />
  );
}
