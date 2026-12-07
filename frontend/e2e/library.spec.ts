import { expect, test } from '@playwright/test';
import {
  apiGet,
  createTextRecord,
  login,
  uniqueWord,
  waitForRecordReady,
  type RecordJson,
} from './helpers.ts';

test('库：检索命中并高亮，打开详情、编辑标签、删除', async ({ page }) => {
  await login(page);
  const word = uniqueWord('kiwi');
  const record = await createTextRecord(page, `周末去果园摘了 ${word}，记得做成果酱`);
  await waitForRecordReady(page, record.id);

  await page.getByRole('link', { name: '库' }).click();
  await page.getByRole('searchbox', { name: '搜索记录' }).fill(word);
  await expect(page).toHaveURL(new RegExp(`[?&]q=${word}`));
  const link = page.locator(`a[href="/library/${record.id}"]`);
  await expect(link.locator('mark')).toHaveText(word);

  // 筛选条件在地址里：刷新后仍然是这次搜索
  await page.reload();
  await expect(page.getByRole('searchbox', { name: '搜索记录' })).toHaveValue(word);
  await expect(link.locator('mark')).toHaveText(word);

  await link.click();
  await expect(page).toHaveURL(`/library/${record.id}`);
  await expect(page.getByText(`周末去果园摘了 ${word}，记得做成果酱`)).toBeVisible();

  await page.getByRole('button', { name: '编辑标签' }).click();
  await page.getByLabel('标签（空格或逗号分隔）').fill('#果园 #果酱');
  await page.getByRole('button', { name: '保存' }).click();
  await expect(page.getByText('#果园')).toBeVisible();
  await expect(page.getByText('#果酱')).toBeVisible();
  await expect
    .poll(async () => (await apiGet<RecordJson>(page, `/api/v1/records/${record.id}`)).tags)
    .toEqual(['果园', '果酱']);

  await page.getByRole('button', { name: '更多操作' }).click();
  await page.getByRole('button', { name: '删除这条记录' }).click();
  await page
    .getByRole('alertdialog', { name: '删除这条记录？' })
    .getByRole('button', { name: '删除' })
    .click();
  await expect(page).toHaveURL(/\/library$/);
  await expect(page.getByText('已删除')).toBeVisible();
  const gone = await page.request.get(`/api/v1/records/${record.id}`);
  expect(gone.status()).toBe(404);
});
