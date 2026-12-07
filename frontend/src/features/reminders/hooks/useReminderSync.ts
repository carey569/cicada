import { useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';

/**
 * Service Worker 通过通知按钮完成或推迟提醒后，会给页面发 { type: 'reminders-changed' }；
 * 收到后让提醒相关查询失效。由 app 布局挂载一次。
 */
export function useReminderSync(): void {
  const queryClient = useQueryClient();
  useEffect(() => {
    if (!('serviceWorker' in navigator)) return undefined;
    const onMessage = (event: MessageEvent<unknown>): void => {
      const data = event.data;
      if (
        typeof data === 'object' &&
        data !== null &&
        'type' in data &&
        data.type === 'reminders-changed'
      ) {
        void queryClient.invalidateQueries({ queryKey: ['reminders'] });
      }
    };
    navigator.serviceWorker.addEventListener('message', onMessage);
    return () => navigator.serviceWorker.removeEventListener('message', onMessage);
  }, [queryClient]);
}
