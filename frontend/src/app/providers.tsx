import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { useEffect, type ReactNode } from 'react';
import { setUnauthorizedHandler } from '../shared/api/client';
import { applyTheme, watchSystemTheme } from '../shared/lib/theme';
import { loginPath } from '../features/auth';
import { router } from './router';

export interface AppProvidersProps {
  queryClient: QueryClient;
  children: ReactNode;
}

/** 全局 Provider：QueryClient、主题；注册请求层的 401 处理（Cookie 中途过期时统一跳登录页）。 */
export function AppProviders({ queryClient, children }: AppProvidersProps) {
  useEffect(() => {
    applyTheme();
    return watchSystemTheme();
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      const { pathname, search } = window.location;
      if (pathname === '/login') return;
      void router.navigate(loginPath(pathname + search), { replace: true });
    });
    return () => setUnauthorizedHandler(undefined);
  }, []);

  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
