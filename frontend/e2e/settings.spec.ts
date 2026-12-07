import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { PASSWORD, login } from './helpers.ts';

test('我：导出全部数据得到 zip，密码错误时提示', async ({ page }) => {
  await login(page);
  await page.getByRole('link', { name: '我' }).click();
  await expect(page.getByRole('heading', { name: /本月用量/ })).toBeVisible();
  await expect(page.getByText(/模型费用 ¥/)).toBeVisible();

  await page.getByRole('button', { name: '导出全部数据' }).click();
  const sheet = page.getByRole('dialog', { name: '导出全部数据' });
  await sheet.getByLabel('密码').fill('wrong password');
  await sheet.getByRole('button', { name: '开始导出' }).click();
  await expect(sheet.getByRole('alert')).toHaveText('密码不正确');
  // 密码错误不会把人踢回登录页
  await expect(page).toHaveURL(/\/settings$/);

  await sheet.getByLabel('密码').fill(PASSWORD);
  const downloading = page.waitForEvent('download');
  await sheet.getByRole('button', { name: '开始导出' }).click();
  const download = await downloading;
  expect(download.suggestedFilename()).toMatch(/\.zip$/);
  const file = await readFile(await download.path());
  expect(file.subarray(0, 2).toString()).toBe('PK');
  await expect(sheet).toBeHidden();
});
