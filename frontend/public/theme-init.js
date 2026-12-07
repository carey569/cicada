// 首屏渲染前设置 data-theme，避免深色模式下闪白。
// 放在独立文件里而不是内联脚本：站点 CSP 是 script-src 'self'，不允许内联脚本。
// 键名和取值与 src/shared/lib/theme.ts 保持一致。
(function () {
  var preference = 'system';
  try {
    preference = localStorage.getItem('cicada.theme') || 'system';
  } catch {
    // 隐私模式下 localStorage 可能不可用，按跟随系统处理
  }
  var dark =
    preference === 'dark' ||
    (preference !== 'light' && window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
})();
