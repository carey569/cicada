import path from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { FIXTURES, login, waitForCreatedRecord, waitForRecordReady } from './helpers.ts';

/** 时间线上指向某条记录的条目 */
function timelineEntry(page: Page, id: string) {
  return page.locator(`a[href="/library/${id}"]`);
}

test.describe('记', () => {
  test.beforeEach(async ({ page }) => {
    await login(page);
  });

  test('记一条文字：先出现本机条目，上传后处理中，每 3 秒刷新直到处理完成', async ({ page }) => {
    const listRequests: number[] = [];
    page.on('request', (request) => {
      const url = new URL(request.url());
      if (request.method() === 'GET' && url.pathname === '/api/v1/records') {
        listRequests.push(Date.now());
      }
    });

    // 【慢】让 fake 模型加工得慢一点，能看到「处理中」
    const input = page.getByRole('textbox', { name: '记录内容' });
    await input.fill('【慢】明天上午把季度计划发给老王');
    const created = waitForCreatedRecord(page, 'text');
    await page.getByRole('button', { name: '保存', exact: true }).click();
    await expect(input).toHaveValue('');

    const id = await created;
    const entry = timelineEntry(page, id);
    await expect(entry.getByText('处理中…')).toBeVisible();
    // 处理完成：「处理中…」消失（靠 3 秒一次的刷新，不需要手动刷新页面）
    await expect(entry.getByText('处理中…')).toBeHidden({ timeout: 20_000 });
    await expect(page.getByRole('region', { name: '本机待上传' })).toBeHidden();

    // 处理期间至少刷新过一次，处理完之后不再刷新
    expect(listRequests.length).toBeGreaterThanOrEqual(2);
    const countAfterReady = listRequests.length;
    await page.waitForTimeout(4000);
    expect(listRequests.length).toBe(countAfterReady);

    await entry.click();
    await expect(page.getByText(/文字 · .* · 已处理/)).toBeVisible();
    await expect(page.getByText('【慢】明天上午把季度计划发给老王')).toBeVisible();
  });

  for (const sample of [
    {
      file: 'photo.png',
      kind: '图片',
      check: (page: Page) => page.getByRole('button', { name: '查看大图' }),
    },
    { file: 'plan.pdf', kind: '文件', check: (page: Page) => page.getByText('quarterly plan') },
    { file: 'voice.ogg', kind: '语音', check: (page: Page) => page.getByText(/（模拟转写）/) },
  ]) {
    test(`上传${sample.kind}（${sample.file}），加工完成后能在详情里看到内容`, async ({ page }) => {
      const created = waitForCreatedRecord(page, 'file');
      await page
        .locator('input[type="file"]:not([capture])')
        .setInputFiles(path.join(FIXTURES, sample.file));
      const sheet = page.getByRole('dialog', { name: '保存附件' });
      await sheet.getByLabel('加一段说明（可选）').fill(`e2e ${sample.kind}`);
      await sheet.getByRole('button', { name: '保存' }).click();
      await expect(sheet).toBeHidden();

      const id = await created;
      await waitForRecordReady(page, id);
      const entry = timelineEntry(page, id);
      await expect(entry.getByText(sample.kind, { exact: true })).toBeVisible();
      await expect(entry.getByText('处理中…')).toBeHidden({ timeout: 10_000 });

      await entry.click();
      await expect(page.getByText(new RegExp(`${sample.kind} · .* · 已处理`))).toBeVisible();
      await expect(sample.check(page)).toBeVisible();
    });
  }

  test('离线时记录先存在本机，恢复联网后自动上传', async ({ page, context }) => {
    // 开发服务器按需加载模块：先等页面代码全部加载完再断网
    await expect(page.getByRole('textbox', { name: '记录内容' })).toBeVisible();
    await page.waitForLoadState('networkidle');
    await context.setOffline(true);
    await expect(page.getByText('离线中，记录会在联网后上传')).toBeVisible();

    await page.getByRole('textbox', { name: '记录内容' }).fill('离线时想到的点子');
    await page.getByRole('button', { name: '保存', exact: true }).click();
    const pending = page.getByRole('region', { name: '本机待上传' });
    await expect(pending.getByText('离线时想到的点子')).toBeVisible();
    await expect(page.getByText('待上传 1')).toBeVisible();

    const created = waitForCreatedRecord(page, 'text');
    await context.setOffline(false);
    const id = await created;
    await expect(pending).toBeHidden();
    await expect(timelineEntry(page, id)).toBeVisible();
    await expect(page.getByText('离线中，记录会在联网后上传')).toBeHidden();
  });
});
