import { useOfflineSync } from '../features/capture';
import { useReminderSync } from '../features/reminders';
import { usePushSync } from '../features/settings';

/**
 * 已登录期间常驻的后台任务：离线队列重放、Service Worker 的提醒变更消息、推送订阅校验。
 * 单独懒加载，布局本身不静态依赖各功能模块，页面代码可以按功能拆包。
 */
export default function BackgroundTasks() {
  useOfflineSync();
  useReminderSync();
  usePushSync();
  return null;
}
