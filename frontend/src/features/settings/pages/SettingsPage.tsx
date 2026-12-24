import { Link } from 'react-router';
import { usePendingUploadCount } from '../../../shared/lib/usePendingUploadCount';
import { Button } from '../../../shared/ui/Button';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { useLogout } from '../../auth';
import { AppVersion } from '../components/AppVersion';
import { ExportButton } from '../components/ExportButton';
import { PushSettings } from '../components/PushSettings';
import { SyncDevices } from '../components/SyncDevices';
import { ThemeSwitch } from '../components/ThemeSwitch';
import { UsageSummary } from '../components/UsageSummary';

/** 我：推送开关与测试推送、iPhone App 设备、本月用量、外观、数据导出、版本、退出登录。 */
export function SettingsPage() {
  const pendingCount = usePendingUploadCount();
  const logout = useLogout();

  return (
    <>
      <PageHeader title="我" />
      <div className="flex flex-col gap-6 px-4 py-4">
        <section aria-labelledby="evolution-heading" className="flex flex-col gap-2">
          <h2 id="evolution-heading" className="text-sm font-semibold text-muted">
            理解与进化
          </h2>
          <div className="grid grid-cols-2 gap-2">
            <Link
              to="/settings/profile"
              className="rounded-xl border border-border bg-surface px-3.5 py-3 text-sm font-medium hover:bg-surface-2"
            >
              我的画像
            </Link>
            <Link
              to="/settings/memories"
              className="rounded-xl border border-border bg-surface px-3.5 py-3 text-sm font-medium hover:bg-surface-2"
            >
              长期记忆
            </Link>
            <Link
              to="/settings/guidelines"
              className="rounded-xl border border-border bg-surface px-3.5 py-3 text-sm font-medium hover:bg-surface-2"
            >
              行为准则
            </Link>
            <Link
              to="/settings/evolutions"
              className="rounded-xl border border-border bg-surface px-3.5 py-3 text-sm font-medium hover:bg-surface-2"
            >
              进化日志
            </Link>
            <Link
              to="/settings/reflections"
              className="col-span-2 rounded-xl border border-border bg-surface px-3.5 py-3 text-sm font-medium hover:bg-surface-2"
            >
              每日回顾与推送设置
            </Link>
          </div>
        </section>
        <section aria-labelledby="push-heading" className="flex flex-col gap-2">
          <h2 id="push-heading" className="text-sm font-semibold text-muted">
            推送通知
          </h2>
          <PushSettings />
        </section>
        <section aria-labelledby="sync-heading" className="flex flex-col gap-2">
          <h2 id="sync-heading" className="text-sm font-semibold text-muted">
            iPhone App
          </h2>
          <SyncDevices />
        </section>
        <UsageSummary />
        <ThemeSwitch />
        <section aria-labelledby="data-heading" className="flex flex-col gap-2">
          <h2 id="data-heading" className="text-sm font-semibold text-muted">
            数据
          </h2>
          <p>本机待上传 {pendingCount} 条</p>
          <ExportButton />
        </section>
        <AppVersion />
        <Button variant="danger" size="lg" onClick={logout.logout} disabled={logout.isPending}>
          退出登录
        </Button>
      </div>
    </>
  );
}
