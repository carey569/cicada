/**
 * 防 CSRF 的自定义请求头（鉴权与安全详细设计 §5.2、共用约定第 10 节第 3 条）。
 * 所有写请求（非 GET）都要带上，包括 Service Worker 里发起的请求。名称和取值只在这里维护。
 */
export const CSRF_HEADER = 'X-Cicada-Csrf';
export const CSRF_VALUE = '1';
