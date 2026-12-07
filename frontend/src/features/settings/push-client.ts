import { arrayBufferToBase64Url, base64UrlToUint8Array } from '../../shared/lib/base64url';
import { deviceLabel, isIos, isStandalone } from '../../shared/lib/platform';
import { readLocal, removeLocal, writeLocal } from '../../shared/lib/storage';
import { createPushSubscription, deletePushSubscription, fetchVapidKey } from './api';
import type { PushStatus } from './model';

/*
 * 浏览器推送订阅（前端设计 §8.5）。状态放在模块级的小 store 里，
 * 「我」页的推送设置和提醒页的引导横幅共用。
 */

export const SUBSCRIPTION_ID_KEY = 'cicada.push.subscriptionId';
const REGISTRATION_TIMEOUT_MS = 5000;

let status: PushStatus | undefined;
const listeners = new Set<() => void>();

function setStatus(next: PushStatus): void {
  if (next === status) return;
  status = next;
  for (const listener of listeners) listener();
}

export function getPushStatusSnapshot(): PushStatus | undefined {
  return status;
}

export function subscribePushStatus(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function isPushSupported(): boolean {
  return 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
}

async function getRegistration(): Promise<ServiceWorkerRegistration | undefined> {
  if (!('serviceWorker' in navigator)) return undefined;
  const existing = await navigator.serviceWorker.getRegistration();
  if (existing) return existing;
  // 首次打开时 Service Worker 可能还在注册，最多等几秒
  return Promise.race([
    navigator.serviceWorker.ready,
    new Promise<undefined>((resolve) =>
      setTimeout(() => resolve(undefined), REGISTRATION_TIMEOUT_MS),
    ),
  ]);
}

async function currentSubscription(): Promise<PushSubscription | null> {
  const registration = await getRegistration();
  return registration ? registration.pushManager.getSubscription() : null;
}

/** 重新检测推送状态。 */
export async function refreshPushStatus(): Promise<PushStatus> {
  let next: PushStatus;
  if (isIos() && !isStandalone()) {
    next = 'needs-install';
  } else if (!isPushSupported()) {
    next = 'unsupported';
  } else if (Notification.permission === 'denied') {
    next = 'denied';
  } else if (Notification.permission === 'granted' && (await currentSubscription()) !== null) {
    next = 'subscribed';
  } else {
    next = 'default';
  }
  setStatus(next);
  return next;
}

function toRequest(subscription: PushSubscription) {
  return {
    endpoint: subscription.endpoint,
    expirationTime: subscription.expirationTime,
    keys: {
      p256dh: arrayBufferToBase64Url(subscription.getKey('p256dh')),
      auth: arrayBufferToBase64Url(subscription.getKey('auth')),
    },
    deviceLabel: deviceLabel(),
  };
}

/**
 * 开启推送。必须在点击事件里直接调用：第一步就请求通知权限（iOS 要求在用户手势中调用）。
 */
export async function enablePush(): Promise<PushStatus> {
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') return refreshPushStatus();
  const publicKey = await fetchVapidKey();
  const registration = await getRegistration();
  if (!registration) throw new Error('Service Worker 还没有就绪，请刷新页面后再试');
  const subscription =
    (await registration.pushManager.getSubscription()) ??
    (await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: base64UrlToUint8Array(publicKey),
    }));
  const created = await createPushSubscription(toRequest(subscription));
  writeLocal(SUBSCRIPTION_ID_KEY, created.id);
  return refreshPushStatus();
}

/** 关闭本设备的推送：退订浏览器订阅，并删除服务端记录。 */
export async function disablePush(): Promise<PushStatus> {
  const subscription = await currentSubscription();
  await subscription?.unsubscribe();
  const id = readLocal(SUBSCRIPTION_ID_KEY);
  removeLocal(SUBSCRIPTION_ID_KEY);
  if (id !== undefined) {
    try {
      await deletePushSubscription(id);
    } catch {
      // 服务端已经没有这条订阅（被清理过）也算关闭成功
    }
  }
  return refreshPushStatus();
}

/**
 * 启动时校验：已授权且本地有订阅时重新提交一次。
 * 订阅可能被浏览器更换，或服务端因 404 / 410 删除了它；后端按 endpoint 去重，重复提交无害。
 */
export async function syncPushSubscription(): Promise<void> {
  if (!isPushSupported() || Notification.permission !== 'granted') return;
  const subscription = await currentSubscription();
  if (!subscription) return;
  const created = await createPushSubscription(toRequest(subscription));
  writeLocal(SUBSCRIPTION_ID_KEY, created.id);
}

export function storedSubscriptionId(): string | undefined {
  return readLocal(SUBSCRIPTION_ID_KEY);
}
