import { z } from 'zod';

// 站点 CSP 不允许 eval（script-src 'self'），关掉 zod 用 new Function 生成校验代码的优化，
// 避免它探测时触发 CSP 违规报告。本文件被页面和 Service Worker 最先引入。
z.config({ jitless: true });

/**
 * 全项目唯一读取 import.meta.env 的地方。
 * VITE_ 开头的变量会打包进前端代码，这里不放任何密钥。
 */
const envSchema = z.object({
  /** 前后端不同源部署时才需要；默认空字符串表示同源。 */
  VITE_API_BASE_URL: z.union([z.literal(''), z.url()]).default(''),
  /** 构建时由 vite.config.ts 注入 package.json 的版本号。 */
  VITE_APP_VERSION: z.string().default('0.0.0'),
});

const env = envSchema.parse(import.meta.env);

export interface AppConfig {
  apiBaseUrl: string;
  appVersion: string;
}

export const config: AppConfig = {
  apiBaseUrl: env.VITE_API_BASE_URL.replace(/\/+$/, ''),
  appVersion: env.VITE_APP_VERSION,
};
