import { useEffect } from 'react';

/**
 * 键盘弹出时让布局贴着键盘：把可见视口的高度写到 CSS 变量 --cc-viewport-height，
 * 布局高度用它（不支持 visualViewport 时退回 100dvh）。兼容性以真机测试为准。
 */
export function useViewportHeight(): void {
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return undefined;
    const root = document.documentElement;
    const update = (): void => {
      root.style.setProperty('--cc-viewport-height', `${viewport.height}px`);
    };
    update();
    viewport.addEventListener('resize', update);
    return () => {
      viewport.removeEventListener('resize', update);
      root.style.removeProperty('--cc-viewport-height');
    };
  }, []);
}
