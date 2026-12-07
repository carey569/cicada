import { Link } from 'react-router';
import { Icon } from '../../../shared/ui/Icon';
import { usePushStatus } from '../hooks/usePushStatus';

/** 提醒页顶部的引导横幅：未开启推送时显示，引导到「我」页开启。 */
export function PushPromptBanner() {
  const status = usePushStatus();
  if (status !== 'default' && status !== 'needs-install') return null;
  return (
    <div className="mx-4 mt-3 flex items-center gap-2 rounded-md bg-primary-soft px-3 py-2 text-sm">
      <Icon name="bell" className="size-5 shrink-0 text-primary" />
      <span className="flex-1">开启推送才能按时收到提醒</span>
      <Link to="/settings" className="shrink-0 font-medium text-primary">
        去开启
      </Link>
    </div>
  );
}
