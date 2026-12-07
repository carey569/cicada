import { expect, test } from '@playwright/test';
import {
  apiGet,
  createReminder,
  login,
  uniqueWord,
  waitForReminderStatus,
  type ReminderJson,
} from './helpers.ts';

/** 明天 09:00（上海时间）的 datetime-local 值 */
function tomorrowAtNine(): string {
  const tomorrow = new Date(Date.now() + 24 * 60 * 60 * 1000);
  const date = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(tomorrow);
  return `${date}T09:00`;
}

test.describe('提醒', () => {
  test.beforeEach(async ({ page }) => {
    await login(page);
  });

  test('新建提醒后出现在「即将到来」，可以删除', async ({ page }) => {
    const title = `交周报 ${uniqueWord('r')}`;
    await page.getByRole('link', { name: '提醒' }).click();
    await page.getByRole('link', { name: '新建' }).click();
    await page.getByLabel('标题').fill(title);
    await page.getByLabel('时间').fill(tomorrowAtNine());
    await page.getByRole('button', { name: '创建提醒' }).click();

    await expect(page).toHaveURL(/\/reminders\/\d+$/);
    await expect(page.getByRole('heading', { name: title })).toBeVisible();
    await expect(page.getByText(/09:00/)).toBeVisible();
    const id = /\/reminders\/(\d+)$/.exec(page.url())?.[1] ?? '';

    await page.getByRole('link', { name: '提醒' }).click();
    await expect(page.getByRole('region', { name: '即将到来' }).getByText(title)).toBeVisible();

    await page
      .getByRole('region', { name: '即将到来' })
      .getByRole('link', { name: new RegExp(title) })
      .click();
    await page.getByRole('button', { name: '删除' }).click();
    await page
      .getByRole('alertdialog', { name: '删除这个提醒？' })
      .getByRole('button', { name: '删除' })
      .click();
    await expect(page).toHaveURL(/\/reminders$/);
    await expect(page.getByRole('region', { name: '即将到来' }).getByText(title)).toBeHidden();
    expect((await apiGet<ReminderJson>(page, `/api/v1/reminders/${id}`)).status).toBe('cancelled');
  });

  test('到点后在「待处理」里推迟，再在详情里完成', async ({ page }) => {
    const title = `给植物浇水 ${uniqueWord('r')}`;
    const reminder = await createReminder(page, title, new Date(Date.now() + 3000));
    await waitForReminderStatus(page, reminder.id, 'fired');

    await page.getByRole('link', { name: '提醒' }).click();
    const fired = page
      .getByRole('region', { name: '待处理' })
      .getByRole('listitem')
      .filter({ hasText: title });
    await fired.getByRole('button', { name: '推迟' }).click();
    const sheet = page.getByRole('dialog', { name: '推迟到' });
    await sheet.getByRole('button', { name: '10 分钟后' }).click();
    await expect(sheet).toBeHidden();
    await expect(page.getByRole('region', { name: '即将到来' }).getByText(title)).toBeVisible();
    const snoozed = await apiGet<ReminderJson>(page, `/api/v1/reminders/${reminder.id}`);
    expect(snoozed.status).toBe('active');
    expect(snoozed.snoozeUntil).not.toBeNull();

    await page
      .getByRole('region', { name: '即将到来' })
      .getByRole('link', { name: new RegExp(title) })
      .click();
    await page.getByRole('button', { name: '完成' }).click();
    // 状态一栏（<dd>）变成「已完成」（同时还有一条「已完成」的轻提示）
    await expect(page.getByRole('definition').filter({ hasText: /^已完成$/ })).toBeVisible();
    await waitForReminderStatus(page, reminder.id, 'done');
    // 已完成的提醒不能再删除或推迟
    await expect(page.getByRole('button', { name: '删除' })).toBeHidden();
    await expect(page.getByRole('button', { name: '推迟' })).toBeHidden();
  });
});
