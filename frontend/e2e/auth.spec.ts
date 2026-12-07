import { expect, test } from '@playwright/test';
import { PASSWORD, login } from './helpers.ts';

test.describe('登录与退出', () => {
  test('未登录时跳到登录页，密码错误有提示，登录后跳回原来的页面', async ({ page }) => {
    await page.goto('/library');
    await expect(page).toHaveURL(/\/login\?next=%2Flibrary/);
    await expect(page.getByRole('heading', { name: 'Cicada' })).toBeVisible();

    await page.getByLabel('密码').fill('not the password');
    await page.getByRole('button', { name: '登录' }).click();
    await expect(page.getByRole('alert')).toHaveText('密码不正确');

    await page.getByLabel('密码').fill(PASSWORD);
    await page.getByRole('button', { name: '登录' }).click();
    await expect(page).toHaveURL(/\/library$/);
    await expect(page.getByRole('heading', { name: '库' })).toBeVisible();
    await expect(page.getByRole('link', { name: '库' })).toHaveAttribute('aria-current', 'page');
  });

  test('退出登录后回到登录页，再打开首页仍要求登录', async ({ page }) => {
    await login(page);
    await page.getByRole('link', { name: '我' }).click();
    await page.getByRole('button', { name: '退出登录' }).click();
    await expect(page).toHaveURL(/\/login$/);

    await page.goto('/');
    await expect(page).toHaveURL(/\/login/);
  });
});
