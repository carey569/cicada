import { useState } from 'react';
import { formatDateTime } from '../../../shared/lib/format-date';
import { Button } from '../../../shared/ui/Button';
import { ConfirmDialog } from '../../../shared/ui/ConfirmDialog';
import type { SyncDevice } from '../model';

export interface SyncDeviceListProps {
  devices: SyncDevice[];
  isRevoking: boolean;
  onRevoke: (id: string) => void;
}

/** 登录过的 iPhone App：最近使用和同步时间，可以撤销（那台设备要在 App 里重新登录）。 */
export function SyncDeviceList({ devices, isRevoking, onRevoke }: SyncDeviceListProps) {
  const [pending, setPending] = useState<SyncDevice | undefined>(undefined);

  if (devices.length === 0) {
    return (
      <p className="text-sm text-muted">
        还没有登录过的 iPhone App。在 iPhone 上的 Cicada App 里用登录密码登录后，会出现在这里。
      </p>
    );
  }
  return (
    <>
      <ul className="flex flex-col gap-2 text-sm">
        {devices.map((device) => (
          <li key={device.id} className="flex items-center justify-between gap-2">
            <div className="flex flex-col">
              <span>
                {device.name}
                <span className="ml-2 text-xs text-muted">
                  {device.access === 'full' ? 'App' : '仅相册同步'}
                </span>
              </span>
              <span className="text-muted">
                {device.lastUsedAt
                  ? `最近使用 ${formatDateTime(device.lastUsedAt)}`
                  : `${formatDateTime(device.createdAt)} 登录，还没用过`}
              </span>
              <span className="text-muted">{syncLine(device)}</span>
              {device.idleDays !== undefined && (
                <span className="text-warning">
                  已经 {device.idleDays} 天没有同步：可能是签名过期了（免费签名 7 天要用 Xcode
                  重新安装），或者 App 被划掉了，打开 App 看看
                </span>
              )}
            </div>
            <Button
              variant="ghost"
              aria-label={`撤销 ${device.name}`}
              onClick={() => setPending(device)}
            >
              撤销
            </Button>
          </li>
        ))}
      </ul>
      <ConfirmDialog
        open={pending !== undefined}
        title={`撤销「${pending?.name ?? ''}」？`}
        message="撤销后这台设备要在 App 里重新登录。已经同步的照片和记录不受影响。"
        confirmLabel="撤销"
        danger
        busy={isRevoking}
        onConfirm={() => {
          if (pending !== undefined) onRevoke(pending.id);
          setPending(undefined);
        }}
        onCancel={() => setPending(undefined)}
      />
    </>
  );
}

function syncLine(device: SyncDevice): string {
  if (!device.photoSyncEnabled) return '没开自动同步';
  return device.lastSyncedAt
    ? `自动同步开着，最近同步 ${formatDateTime(device.lastSyncedAt)}`
    : '自动同步开着，还没有同步过';
}
