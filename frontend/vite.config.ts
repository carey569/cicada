/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { VitePWA } from 'vite-plugin-pwa';

// 浅色 / 深色主题的背景色，与 src/app/styles/tokens.css 的 --color-bg 保持一致
const THEME_COLOR_LIGHT = '#f7f7f5';

// 「我」页显示的版本号：构建时传入的 VITE_APP_VERSION（Docker 构建参数）优先，
// 否则用 package.json 的 version（通过 pnpm 运行脚本时就是 npm_package_version）
const APP_VERSION =
  [process.env.VITE_APP_VERSION, process.env.npm_package_version].find(
    (value) => value !== undefined && value !== '',
  ) ?? '0.0.0';

// https://vite.dev/config/
export default defineConfig({
  define: {
    'import.meta.env.VITE_APP_VERSION': JSON.stringify(APP_VERSION),
  },
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      strategies: 'injectManifest',
      srcDir: 'src',
      filename: 'sw.ts',
      registerType: 'prompt',
      // 由 app 中的 useRegisterSW 注册，不往 index.html 注入内联脚本（CSP 不允许内联脚本）
      injectRegister: false,
      injectManifest: {
        globPatterns: ['**/*.{js,css,html,svg,png,webp,woff2}'],
      },
      manifest: {
        name: 'Cicada',
        short_name: 'Cicada',
        description: '个人第二大脑',
        lang: 'zh-CN',
        start_url: '/',
        scope: '/',
        display: 'standalone',
        background_color: THEME_COLOR_LIGHT,
        theme_color: THEME_COLOR_LIGHT,
        icons: [
          { src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: '/icons/icon-512.png', sizes: '512x512', type: 'image/png' },
          {
            src: '/icons/icon-maskable-512.png',
            sizes: '512x512',
            type: 'image/png',
            purpose: 'maskable',
          },
        ],
      },
      devOptions: { enabled: true, type: 'module' },
    }),
  ],
  server: {
    proxy: {
      '/api': { target: 'http://localhost:8000' },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
    // e2e/ 下是 Playwright 的端到端测试，由 pnpm e2e 运行
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
