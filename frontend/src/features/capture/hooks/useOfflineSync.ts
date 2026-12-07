import { useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import { getOfflineQueue } from '../queue-instance';

/**
 * 离线队列的重放时机：App 启动（登录后）、online 事件、页面重新可见；
 * 入队和每次上传成功后的重放由队列自己处理。由 app 布局挂载一次。
 * Safari 不支持 Background Sync，所以只在页面打开时上传。
 */
export function useOfflineSync(): void {
  const queryClient = useQueryClient();
  useEffect(() => {
    const queue = getOfflineQueue();
    const offUploaded = queue.onUploaded(() =>
      queryClient.invalidateQueries({ queryKey: ['records', 'list'] }),
    );
    const flush = (): void => void queue.flush();
    const onVisible = (): void => {
      if (document.visibilityState === 'visible') flush();
    };
    queue.resume();
    flush();
    window.addEventListener('online', flush);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      offUploaded();
      window.removeEventListener('online', flush);
      document.removeEventListener('visibilitychange', onVisible);
      // 离开已登录区域（退出、会话过期）时暂停，登录后继续
      queue.pause();
    };
  }, [queryClient]);
}
