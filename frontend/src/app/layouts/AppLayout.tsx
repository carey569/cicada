import { Suspense } from 'react';
import { Outlet } from 'react-router';
import { useViewportHeight } from '../../shared/lib/useViewportHeight';
import { Loading } from '../../shared/ui/Loading';
import { ToastViewport } from '../../shared/ui/ToastViewport';
import { BackgroundTasksLoader } from '../BackgroundTasksLoader';
import { AppTabBar } from './AppTabBar';
import { OfflineBanner } from './OfflineBanner';
import { UpdatePrompt } from './UpdatePrompt';

/** 已登录页面的布局：顶部全局提示 + 页面内容（可滚动）+ 底部导航。 */
export function AppLayout() {
  useViewportHeight();
  return (
    <div className="flex h-[var(--cc-viewport-height,100dvh)] flex-col">
      <OfflineBanner />
      <UpdatePrompt />
      <main className="relative min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto h-full w-full max-w-content">
          <Suspense fallback={<Loading />}>
            <Outlet />
          </Suspense>
        </div>
      </main>
      <AppTabBar />
      <ToastViewport />
      <BackgroundTasksLoader />
    </div>
  );
}
