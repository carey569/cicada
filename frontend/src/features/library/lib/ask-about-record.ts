/**
 * 「就这条记录提问」：跳到问答页并预填输入框。
 * 用路由路径字符串而不 import chat 模块，避免功能之间互相依赖。
 */
export function askAboutRecordPath(recordId: string): string {
  const prefill = `关于这条记录 [#${recordId}]：`;
  return `/chat?prefill=${encodeURIComponent(prefill)}`;
}
