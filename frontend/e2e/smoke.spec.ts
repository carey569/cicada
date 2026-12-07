import { expect, test } from '@playwright/test';

test('未登录时进入登录页', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveURL(/login/);
});
