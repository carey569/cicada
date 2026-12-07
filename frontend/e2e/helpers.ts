import { expect, type APIResponse, type Page } from '@playwright/test';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

/** 与 backend/scripts/e2e-server.sh 一致 */
export const PASSWORD = process.env.CICADA_E2E_PASSWORD ?? 'e2e correct horse battery';

/** 测试素材目录（小图片、PDF、短音频） */
export const FIXTURES = path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures');

/** 写请求都要带的防 CSRF 头（与 src/shared/api/csrf.ts 一致） */
const CSRF = { 'X-Cicada-Csrf': '1' };

interface Envelope<T> {
  code: string;
  message: string;
  data: T;
}

/** APIResponse（page.request）和 Response（page.waitForResponse）都满足 */
type JsonResponse = Pick<APIResponse, 'json' | 'url'>;

async function unwrap<T>(response: JsonResponse): Promise<T> {
  const body: Envelope<T> = await response.json();
  expect(body.code, `${response.url()} → ${body.message}`).toBe('OK');
  return body.data;
}

/** 在登录页输入密码登录，回到首页。 */
export async function login(page: Page, next = '/'): Promise<void> {
  await page.goto(next === '/' ? '/login' : `/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel('密码').fill(PASSWORD);
  await page.getByRole('button', { name: '登录' }).click();
  await expect(page.getByRole('navigation', { name: '主导航' })).toBeVisible();
}

/** 通过接口调用（共用页面的 Cookie；经 Vite 代理到后端）。 */
export async function apiGet<T>(page: Page, url: string): Promise<T> {
  return unwrap<T>(await page.request.get(url));
}

export async function apiPost<T>(page: Page, url: string, data: unknown): Promise<T> {
  return unwrap<T>(await page.request.post(url, { data, headers: CSRF }));
}

export interface RecordJson {
  id: string;
  status: 'pending' | 'processing' | 'ready' | 'failed';
  title: string | null;
  tags: string[];
  content?: string;
  error: { code: string; message: string } | null;
}

/** 新建一条文字记录（不经过界面），返回记录。 */
export async function createTextRecord(page: Page, text: string): Promise<RecordJson> {
  return apiPost<RecordJson>(page, '/api/v1/records', { text });
}

/** 等后台加工完一条记录，返回详情。 */
export async function waitForRecordReady(page: Page, id: string): Promise<RecordJson> {
  let record: RecordJson | undefined;
  await expect
    .poll(
      async () => {
        record = await apiGet<RecordJson>(page, `/api/v1/records/${id}`);
        return record.status;
      },
      { timeout: 30_000, intervals: [500] },
    )
    .toBe('ready');
  if (!record) throw new Error('没有拿到记录');
  return record;
}

export interface ReminderJson {
  id: string;
  title: string;
  status: 'active' | 'fired' | 'missed' | 'done' | 'cancelled';
  snoozeUntil: string | null;
}

/** 新建一个提醒（不经过界面）。 */
export async function createReminder(
  page: Page,
  title: string,
  fireAt: Date,
): Promise<ReminderJson> {
  return apiPost<ReminderJson>(page, '/api/v1/reminders', {
    title,
    fireAt: fireAt.toISOString(),
  });
}

/** 等提醒变成某个状态（worker 到点触发、或操作之后）。 */
export async function waitForReminderStatus(
  page: Page,
  id: string,
  status: ReminderJson['status'],
): Promise<ReminderJson> {
  let reminder: ReminderJson | undefined;
  await expect
    .poll(
      async () => {
        reminder = await apiGet<ReminderJson>(page, `/api/v1/reminders/${id}`);
        return reminder.status;
      },
      { timeout: 30_000, intervals: [500] },
    )
    .toBe(status);
  if (!reminder) throw new Error('没有拿到提醒');
  return reminder;
}

/** 等下一次「新建记录」接口返回（界面上点保存之后），拿到记录 id。 */
export function waitForCreatedRecord(page: Page, kind: 'text' | 'file'): Promise<string> {
  const suffix = kind === 'text' ? '/api/v1/records' : '/api/v1/records/files';
  return page
    .waitForResponse(
      (response) =>
        response.request().method() === 'POST' &&
        new URL(response.url()).pathname === suffix &&
        response.ok(),
    )
    .then(async (response) => (await unwrap<RecordJson>(response)).id);
}

/**
 * 一个不会和其它测试撞上的词（小写字母和数字，分词后是一个完整的词），
 * 检索、引用时用来只命中自己的记录。
 */
export function uniqueWord(prefix: string): string {
  return `${prefix}${Date.now().toString(36)}${Math.floor(Math.random() * 1000)}`;
}
