/*
 * 运行环境判断。只在函数里访问 navigator / window，模块顶层不访问。
 */

interface NavigatorWithStandalone extends Navigator {
  standalone?: boolean;
}

function hasStandaloneFlag(nav: Navigator): nav is NavigatorWithStandalone {
  return 'standalone' in nav;
}

/** iPhone / iPad（iPadOS 13+ 的 UA 伪装成 Mac，用触点数区分）。 */
export function isIos(): boolean {
  const ua = navigator.userAgent;
  if (/iPhone|iPad|iPod/.test(ua)) return true;
  return /Macintosh/.test(ua) && navigator.maxTouchPoints > 1;
}

/** 是否从主屏幕以独立应用方式打开。 */
export function isStandalone(): boolean {
  const media =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(display-mode: standalone)').matches;
  return media || (hasStandaloneFlag(navigator) && navigator.standalone === true);
}

/**
 * 是否按桌面方式处理回车：有精细指针（鼠标）时回车 / Ctrl+Enter 提交；
 * 触屏设备回车换行，点按钮提交。
 */
export function prefersKeyboardSubmit(): boolean {
  if (typeof window.matchMedia !== 'function') return true;
  return window.matchMedia('(pointer: fine)').matches;
}

/** 给推送订阅起一个看得懂的设备名：iPhone Safari、Android Chrome、Mac Chrome… */
export function deviceLabel(): string {
  const ua = navigator.userAgent;
  let device = '设备';
  if (/iPhone/.test(ua)) device = 'iPhone';
  else if (/iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) {
    device = 'iPad';
  } else if (/Android/.test(ua)) device = 'Android';
  else if (/Macintosh/.test(ua)) device = 'Mac';
  else if (/Windows/.test(ua)) device = 'Windows';
  else if (/Linux/.test(ua)) device = 'Linux';
  let browser = '浏览器';
  if (/Edg\//.test(ua)) browser = 'Edge';
  else if (/Firefox\//.test(ua)) browser = 'Firefox';
  else if (/Chrome\//.test(ua) || /CriOS\//.test(ua)) browser = 'Chrome';
  else if (/Safari\//.test(ua)) browser = 'Safari';
  return `${device} ${browser}`;
}
