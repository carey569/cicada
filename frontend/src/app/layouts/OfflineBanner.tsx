import { useOnlineStatus } from '../../shared/lib/useOnlineStatus';
import { Icon } from '../../shared/ui/Icon';

/** 离线条：navigator.onLine 为 false 时显示。 */
export function OfflineBanner() {
  const online = useOnlineStatus();
  if (online) return null;
  return (
    <div
      role="status"
      className="flex items-center justify-center gap-2 bg-warning-soft px-4 pt-[calc(env(safe-area-inset-top)+0.25rem)] pb-1 text-sm text-warning"
    >
      <Icon name="offline" className="size-4" />
      离线中，记录会在联网后上传
    </div>
  );
}
