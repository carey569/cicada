import { lazy, Suspense, useCallback, useState } from 'react';
import { SilentBoundary } from './SilentBoundary';

const load = () => import('./BackgroundTasks');

/**
 * 懒加载后台任务（离线队列重放、提醒变更消息、推送订阅校验）。
 * 加载失败时不影响页面，网络恢复后换一个新的懒加载实例重试（React.lazy 会缓存失败结果）。
 */
export function BackgroundTasksLoader() {
  const [loader, setLoader] = useState(() => ({ attempt: 0, Tasks: lazy(load) }));
  const retry = useCallback(() => {
    setLoader((previous) => ({ attempt: previous.attempt + 1, Tasks: lazy(load) }));
  }, []);
  const { Tasks } = loader;
  return (
    <SilentBoundary key={loader.attempt} onRetry={retry}>
      <Suspense fallback={null}>
        <Tasks />
      </Suspense>
    </SilentBoundary>
  );
}
