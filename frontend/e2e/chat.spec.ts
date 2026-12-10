import { expect, test, type Page } from '@playwright/test';
import { apiGet, createTextRecord, login, uniqueWord, waitForRecordReady } from './helpers.ts';

interface ConversationJson {
  turns: Array<{ id: string; status: string; answer: string }>;
}

async function ask(page: Page, question: string): Promise<void> {
  await page.getByRole('textbox', { name: '问题' }).fill(question);
  await page.getByRole('button', { name: '发送' }).click();
}

function conversationIdOf(page: Page): string {
  const match = /\/chat\/(\d+)/.exec(new URL(page.url()).pathname);
  if (!match?.[1]) throw new Error(`不是会话页：${page.url()}`);
  return match[1];
}

test.describe('问', () => {
  test.beforeEach(async ({ page }) => {
    await login(page);
  });

  test('提问后流式回答，带引用卡片，点引用进入记录详情', async ({ page }) => {
    const word = uniqueWord('pitaya');
    const record = await createTextRecord(page, `${word} 是这周在菜市场买的水果，很甜`);
    await waitForRecordReady(page, record.id);

    await page.getByRole('link', { name: '问' }).click();
    await expect(page.getByRole('button', { name: '我最近记了哪些想法？' })).toBeVisible();
    const stream = page.waitForResponse(
      (r) => r.request().method() === 'POST' && /\/conversations\/\d+\/messages$/.test(r.url()),
    );
    await ask(page, word);

    await expect(page).toHaveURL(/\/chat\/\d+$/);
    await expect(page.getByText(word, { exact: true })).toBeVisible(); // 用户消息
    // 工具状态行只在流式进行中显示，fake 模型几毫秒就答完，所以检查服务端确实发了工具事件
    const events = await (await stream).text();
    expect(events).toContain('event: tool_start');
    expect(events).toContain('event: citation');
    const chip = page.getByRole('link', { name: new RegExp(`^引用记录 #${record.id}`) });
    await expect(chip).toBeVisible();
    const card = page.getByLabel('引用的记录').locator(`a[href="/library/${record.id}"]`);
    await expect(card).toContainText(`${word} 是这周`);
    await expect(page.getByRole('button', { name: '发送' })).toBeVisible();

    // 回答以服务端会话日志为准：刷新后仍能看到引用
    await page.reload();
    await expect(chip).toBeVisible();

    await chip.click();
    await expect(page).toHaveURL(`/library/${record.id}`);
    await expect(page.getByText(`${word} 是这周在菜市场买的水果，很甜`)).toBeVisible();
  });

  test('对话里说「提醒我……」后出现提醒卡片，点开是提醒详情', async ({ page }) => {
    await page.getByRole('link', { name: '问' }).click();
    await ask(page, '明天提醒我给妈妈打电话');
    const card = page.getByRole('link', { name: /已设提醒/ });
    await expect(card).toBeVisible();
    // 回答刚完成时，读屏用的播报区里也有同一段文字，只看正文那一处
    await expect(page.getByRole('paragraph').filter({ hasText: '已经帮你设好提醒' })).toBeVisible();

    await card.click();
    await expect(page).toHaveURL(/\/reminders\/\d+$/);
    await expect(page.getByRole('heading', { name: /给妈妈打电话/ })).toBeVisible();
    await expect(page.getByText('来自对话')).toBeVisible();
  });

  test('停止生成：保留已收到的文字，服务端这一轮标为已取消', async ({ page }) => {
    await page.getByRole('link', { name: '问' }).click();
    // 【慢】让 fake 模型每段回答之间停一会儿
    await ask(page, '【慢】随便聊聊今天的天气');
    await expect(page.getByText(/（模拟回答）/)).toBeVisible();
    await page.getByRole('button', { name: '停止生成' }).click();

    await expect(page.getByText('已停止')).toBeVisible();
    await expect(page.getByText(/（模拟回答）/)).toBeVisible();
    await expect(page.getByRole('button', { name: '发送' })).toBeVisible();

    const id = conversationIdOf(page);
    await expect
      .poll(
        async () =>
          (await apiGet<ConversationJson>(page, `/api/v1/conversations/${id}`)).turns.at(-1)
            ?.status,
      )
      .toBe('cancelled');
    // 后面的分段不会再到达
    await page.waitForTimeout(3000);
    await expect(page.getByText('已停止')).toBeVisible();
  });
});
