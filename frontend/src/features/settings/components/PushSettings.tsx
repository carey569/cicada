import { Button } from '../../../shared/ui/Button';
import type { PushStatus } from '../model';
import { usePushDevices } from '../hooks/usePushDevices';
import { usePushSubscription } from '../hooks/usePushSubscription';
import { IosInstallGuide } from './IosInstallGuide';
import { PushDeviceList } from './PushDeviceList';

const STATUS_TEXT: Readonly<Record<PushStatus, string>> = {
  unsupported: '当前浏览器不支持推送通知',
  'needs-install': '需要先添加到主屏幕',
  default: '未开启',
  denied: '通知权限已被拒绝',
  subscribed: '已开启',
};

/** 推送通知：本设备开关、测试推送、已开启的设备。 */
export function PushSettings() {
  const { status, enable, disable, sendTest, isWorking } = usePushSubscription();
  const devices = usePushDevices(status !== undefined && status !== 'unsupported');

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <span>本设备：{status === undefined ? '检测中…' : STATUS_TEXT[status]}</span>
        {status === 'subscribed' && (
          <Button size="sm" onClick={disable} disabled={isWorking}>
            关闭
          </Button>
        )}
        {(status === 'default' || status === 'needs-install') && (
          <Button
            variant="primary"
            size="sm"
            onClick={enable}
            disabled={isWorking || status === 'needs-install'}
          >
            开启推送
          </Button>
        )}
      </div>
      {status === 'needs-install' && <IosInstallGuide />}
      {status === 'denied' && (
        <p role="alert" className="text-sm text-warning">
          通知权限已被拒绝，请在系统设置里为 Cicada 打开通知
        </p>
      )}
      {status === 'subscribed' && (
        <Button onClick={sendTest} disabled={isWorking} className="self-start">
          发送测试推送
        </Button>
      )}
      {devices.data && <PushDeviceList devices={devices.data} />}
    </div>
  );
}
