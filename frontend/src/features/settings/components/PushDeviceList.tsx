import { formatDateTime } from '../../../shared/lib/format-date';
import type { PushDevice } from '../model';

export interface PushDeviceListProps {
  devices: PushDevice[];
}

/** 已开启推送的设备，以及最近一次送达情况。 */
export function PushDeviceList({ devices }: PushDeviceListProps) {
  if (devices.length === 0) {
    return <p className="text-sm text-muted">还没有设备开启推送，提醒到点时收不到通知。</p>;
  }
  return (
    <ul className="flex flex-col gap-1 text-sm">
      {devices.map((device) => (
        <li key={device.id} className="flex flex-col">
          <span>{device.label}</span>
          <span className="text-muted">
            {device.lastOkAt ? `最近送达 ${formatDateTime(device.lastOkAt)}` : '还没有送达记录'}
          </span>
          {device.needsAttention && (
            <span className="text-warning">
              这台设备最近没有成功收到推送，请在那台设备上重新开启推送
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}
