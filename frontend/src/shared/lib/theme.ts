import { readLocal, writeLocal } from './storage';

/*
 * 深色模式：<html data-theme="light|dark">。偏好存在 localStorage（键 cicada.theme，不是敏感信息）。
 * public/theme-init.js 在首屏渲染前做同样的事，键名和取值要和这里一致。
 */

export type ThemePreference = 'system' | 'light' | 'dark';
export type ResolvedTheme = 'light' | 'dark';

export const THEME_STORAGE_KEY = 'cicada.theme';

/** 与 src/app/styles/tokens.css 的 --color-bg 一致，用于 <meta name="theme-color"> */
const THEME_COLORS: Readonly<Record<ResolvedTheme, string>> = {
  light: '#f7f7f5',
  dark: '#141614',
};

const listeners = new Set<() => void>();

function isThemePreference(value: string | undefined): value is ThemePreference {
  return value === 'system' || value === 'light' || value === 'dark';
}

export function getThemePreference(): ThemePreference {
  const stored = readLocal(THEME_STORAGE_KEY);
  return isThemePreference(stored) ? stored : 'system';
}

function systemPrefersDark(): boolean {
  return (
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-color-scheme: dark)').matches
  );
}

export function resolveTheme(preference: ThemePreference, systemDark: boolean): ResolvedTheme {
  if (preference === 'system') return systemDark ? 'dark' : 'light';
  return preference;
}

/** 把当前偏好应用到页面。 */
export function applyTheme(): void {
  const theme = resolveTheme(getThemePreference(), systemPrefersDark());
  document.documentElement.dataset.theme = theme;
  for (const meta of document.querySelectorAll('meta[name="theme-color"]')) {
    meta.setAttribute('content', THEME_COLORS[theme]);
  }
}

export function setThemePreference(preference: ThemePreference): void {
  writeLocal(THEME_STORAGE_KEY, preference);
  applyTheme();
  for (const listener of listeners) listener();
}

export function subscribeTheme(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** 「跟随系统」时监听系统深浅色变化；返回取消监听的函数。 */
export function watchSystemTheme(): () => void {
  if (typeof window.matchMedia !== 'function') return () => undefined;
  const media = window.matchMedia('(prefers-color-scheme: dark)');
  const onChange = (): void => {
    if (getThemePreference() === 'system') applyTheme();
  };
  media.addEventListener('change', onChange);
  return () => media.removeEventListener('change', onChange);
}
