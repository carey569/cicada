import { Icon } from '../../../shared/ui/Icon';

/** iOS 在 Safari 里（未添加到主屏幕）打开时的引导：添加到主屏幕后才能开启推送。 */
export function IosInstallGuide() {
  return (
    <div className="rounded-md bg-surface-2 p-3 text-sm">
      <p className="mb-2 font-medium">在 iPhone 上接收提醒，需要先把 Cicada 添加到主屏幕：</p>
      <ol className="flex list-decimal flex-col gap-1 pl-5">
        <li>
          点击 Safari 底部的「分享」
          <Icon name="share" className="mx-1 inline size-4 align-text-bottom" />
        </li>
        <li>选择「添加到主屏幕」</li>
        <li>从主屏幕打开 Cicada，再回到这里开启推送</li>
      </ol>
      <p className="mt-2 text-muted">需要 iOS 16.4 及以上。</p>
    </div>
  );
}
