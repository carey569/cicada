import { defineConfig, devices } from '@playwright/test';

/**
 * 端到端测试：启动真实后端（fake 模型，不需要密钥）和 Vite 开发服务器，用本机 Chrome 跑。
 *
 * 前置条件：本地 PostgreSQL（含 pgvector）可用，默认地址见 backend/scripts/e2e-server.sh。
 * 运行：pnpm e2e
 */
export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5173',
    channel: 'chrome',
    trace: 'retain-on-failure',
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
  },
  projects: [{ name: 'mobile-chrome', use: { ...devices['Pixel 7'], channel: 'chrome' } }],
  webServer: [
    {
      command: '../backend/scripts/e2e-server.sh',
      url: 'http://127.0.0.1:8000/api/v1/health/ready',
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: 'pipe',
      stderr: 'pipe',
    },
    {
      command: 'pnpm dev --port 5173 --strictPort',
      url: 'http://localhost:5173',
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
