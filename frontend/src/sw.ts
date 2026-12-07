/// <reference lib="webworker" />
/*
 * Service Worker（vite-plugin-pwa 的 injectManifest 模式）：缓存应用外壳、接收推送、处理通知按钮。
 * 只能 import shared（dependency-cruiser 规则 service-worker-uses-shared-only）；
 * 推送的点击跳转用路由路径字符串，不 import 页面组件。
 */
import {
  cleanupOutdatedCaches,
  createHandlerBoundToURL,
  precacheAndRoute,
  type PrecacheEntry,
} from 'workbox-precaching';
import { NavigationRoute, registerRoute } from 'workbox-routing';
import { request } from './shared/api/client';
import { arrayBufferToBase64Url, base64UrlToUint8Array } from './shared/lib/base64url';
import { parsePushPayload, sanitizeInternalPath } from './shared/lib/push-payload';

declare const self: ServiceWorkerGlobalScope & {
  __WB_MANIFEST: Array<PrecacheEntry | string>;
};

// ---------- 应用外壳 ----------

// oxlint-disable-next-line no-underscore-dangle -- __WB_MANIFEST 是 workbox injectManifest 约定的占位符名字
precacheAndRoute(self.__WB_MANIFEST);
cleanupOutdatedCaches();

// 单页应用：导航请求回退到 index.html；/api/ 不回退。
// 不注册任何 /api/ 的运行时缓存：数据一律走网络，避免显示过期或不该留在本机的内容。
// 开发模式下预缓存清单里只有入口页，只回退根路径（vite-plugin-pwa 的建议做法）。
registerRoute(
  new NavigationRoute(createHandlerBoundToURL('index.html'), {
    allowlist: import.meta.env.DEV ? [/^\/$/] : undefined,
    denylist: [/^\/api\//],
  }),
);

function isMessageOfType(data: unknown, type: string): boolean {
  return typeof data === 'object' && data !== null && 'type' in data && data.type === type;
}

self.addEventListener('message', (event) => {
  if (isMessageOfType(event.data, 'SKIP_WAITING')) void self.skipWaiting();
});

// ---------- 推送 ----------

const ICON = '/icons/icon-192.png';
const BADGE = '/icons/badge-72.png';

interface NotificationData {
  url: string;
  kind?: string | undefined;
  reminderId?: string | undefined;
  fireId?: string | undefined;
}

/** TypeScript 的 NotificationOptions 没有 actions（只在 Service Worker 中可用），这里补上 */
interface ServiceWorkerNotificationOptions extends NotificationOptions {
  actions?: Array<{ action: string; title: string }>;
}

function readPushText(data: PushMessageData | null): string | undefined {
  try {
    return data?.text();
  } catch {
    return undefined;
  }
}

self.addEventListener('push', (event) => {
  // 按共用约定第 7 节校验；不合法时显示通用文案（每条推送都必须显示通知）
  const payload = parsePushPayload(readPushText(event.data));
  const data: NotificationData = { url: payload.url, ...payload.data };
  const options: ServiceWorkerNotificationOptions = {
    body: payload.body,
    tag: payload.tag, // 同一提醒的通知互相替换
    data,
    actions: payload.actions, // iOS 不显示
    icon: ICON,
    badge: BADGE,
  };
  event.waitUntil(self.registration.showNotification(payload.title, options));
});

function toNotificationData(value: unknown): NotificationData {
  if (typeof value !== 'object' || value === null) return { url: '/' };
  const pick = (key: string): string | undefined => {
    const field: unknown = Reflect.get(value, key);
    return typeof field === 'string' ? field : undefined;
  };
  return {
    url: sanitizeInternalPath(pick('url')),
    kind: pick('kind'),
    reminderId: pick('reminderId'),
    fireId: pick('fireId'),
  };
}

async function notifyClients(message: { type: string }): Promise<void> {
  const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  for (const client of clients) client.postMessage(message);
}

/** 已有窗口就聚焦并导航，否则打开新窗口。 */
async function focusOrOpen(url: string): Promise<void> {
  const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  for (const client of clients) {
    try {
      const focused = await client.focus();
      await focused.navigate(url);
      return;
    } catch {
      // 不受控制的窗口不能导航，继续尝试下一个或打开新窗口
    }
  }
  await self.clients.openWindow(url);
}

/** 通知按钮只作用于这一次触发（fireId），重复点击不会推迟两次。 */
async function runReminderAction(
  action: string,
  reminderId: string,
  fireId?: string,
): Promise<void> {
  const base = `/api/v1/reminders/${encodeURIComponent(reminderId)}`;
  if (action === 'complete') {
    await request(`${base}/complete`, {
      method: 'POST',
      body: fireId === undefined ? {} : { fireId },
    });
  } else {
    await request(`${base}/snooze`, {
      method: 'POST',
      body: fireId === undefined ? { option: '10m' } : { option: '10m', fireId },
    });
  }
}

function pendingActionUrl(reminderId: string, action: string, fireId?: string): string {
  const params = new URLSearchParams({ pendingAction: action });
  if (fireId !== undefined) params.set('fireId', fireId);
  return `/reminders/${encodeURIComponent(reminderId)}?${params.toString()}`;
}

async function handleClick(action: string, data: NotificationData): Promise<void> {
  const isReminderAction = action === 'complete' || action === 'snooze-10m';
  if (data.kind === 'reminder' && data.reminderId !== undefined && isReminderAction) {
    try {
      await runReminderAction(action, data.reminderId, data.fireId);
      await notifyClients({ type: 'reminders-changed' });
    } catch {
      // 未登录、网络失败等：打开提醒页并带上 pendingAction，由页面（必要时先登录）补做同一个请求
      await focusOrOpen(pendingActionUrl(data.reminderId, action, data.fireId));
    }
    return;
  }
  await focusOrOpen(data.url);
}

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const data = toNotificationData(event.notification.data);
  event.waitUntil(handleClick(event.action, data));
});

// ---------- 订阅更换 ----------

interface VapidKeyDto {
  publicKey: string;
}

async function resubscribe(oldKey: ArrayBuffer | null): Promise<void> {
  const applicationServerKey =
    oldKey ??
    base64UrlToUint8Array(
      (await request<VapidKeyDto>('/api/v1/push-subscriptions/vapid-public-key')).publicKey,
    );
  const subscription = await self.registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey,
  });
  await request('/api/v1/push-subscriptions', {
    method: 'POST',
    body: {
      endpoint: subscription.endpoint,
      expirationTime: subscription.expirationTime,
      keys: {
        p256dh: arrayBufferToBase64Url(subscription.getKey('p256dh')),
        auth: arrayBufferToBase64Url(subscription.getKey('auth')),
      },
    },
  });
}

// 各浏览器对 pushsubscriptionchange 的支持不一致；App 启动时的订阅校验是兜底
self.addEventListener('pushsubscriptionchange', (event: Event) => {
  if (!(event instanceof ExtendableEvent)) return;
  const old: unknown = Reflect.get(event, 'oldSubscription');
  const oldKey = old instanceof PushSubscription ? old.options.applicationServerKey : null;
  event.waitUntil(resubscribe(oldKey).catch(() => undefined));
});
