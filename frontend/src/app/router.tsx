import { createBrowserRouter, type RouteObject } from 'react-router';
import { NotFoundPage } from '../shared/ui/NotFoundPage';
import { LoginPage } from '../features/auth';
import { RequireAuth } from './guards';
import { AppLayout } from './layouts/AppLayout';
import {
  AlbumDetailPage,
  AlbumListPage,
  CapturePage,
  ChatPage,
  RecordDetailPage,
  RecordListPage,
  ReminderDetailPage,
  ReminderEditPage,
  ReminderListPage,
  SettingsPage,
} from './lazy-pages';
import { RouteErrorPage } from './RouteErrorPage';

const errorElement = <RouteErrorPage />;

export const routes: RouteObject[] = [
  {
    path: '/login',
    element: <LoginPage />,
    errorElement,
  },
  {
    path: '/',
    element: (
      <RequireAuth>
        <AppLayout />
      </RequireAuth>
    ),
    errorElement,
    children: [
      { index: true, element: <CapturePage />, errorElement },
      // 可选参数：新对话创建后地址从 /chat 换成 /chat/:id 时页面不重新挂载，流式回答不中断
      { path: 'chat/:conversationId?', element: <ChatPage />, errorElement },
      { path: 'reminders', element: <ReminderListPage />, errorElement },
      { path: 'reminders/new', element: <ReminderEditPage />, errorElement },
      { path: 'reminders/:reminderId', element: <ReminderDetailPage />, errorElement },
      { path: 'reminders/:reminderId/edit', element: <ReminderEditPage />, errorElement },
      { path: 'library', element: <RecordListPage />, errorElement },
      { path: 'library/albums', element: <AlbumListPage />, errorElement },
      { path: 'library/albums/:albumId', element: <AlbumDetailPage />, errorElement },
      { path: 'library/:recordId', element: <RecordDetailPage />, errorElement },
      { path: 'settings', element: <SettingsPage />, errorElement },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
];

export const router = createBrowserRouter(routes);
