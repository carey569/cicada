import { lazy } from 'react';

// 页面懒加载，从各功能的 index.ts 引入
export const CapturePage = lazy(() =>
  import('../features/capture').then((m) => ({ default: m.CapturePage })),
);
export const ChatPage = lazy(() =>
  import('../features/chat').then((m) => ({ default: m.ChatPage })),
);
export const ReminderListPage = lazy(() =>
  import('../features/reminders').then((m) => ({ default: m.ReminderListPage })),
);
export const ReminderEditPage = lazy(() =>
  import('../features/reminders').then((m) => ({ default: m.ReminderEditPage })),
);
export const ReminderDetailPage = lazy(() =>
  import('../features/reminders').then((m) => ({ default: m.ReminderDetailPage })),
);
export const RecordListPage = lazy(() =>
  import('../features/library').then((m) => ({ default: m.RecordListPage })),
);
export const RecordDetailPage = lazy(() =>
  import('../features/library').then((m) => ({ default: m.RecordDetailPage })),
);
export const AlbumListPage = lazy(() =>
  import('../features/library').then((m) => ({ default: m.AlbumListPage })),
);
export const AlbumDetailPage = lazy(() =>
  import('../features/library').then((m) => ({ default: m.AlbumDetailPage })),
);
export const SettingsPage = lazy(() =>
  import('../features/settings').then((m) => ({ default: m.SettingsPage })),
);
