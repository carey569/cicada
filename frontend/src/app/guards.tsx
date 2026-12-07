import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router';
import { errorCode, isApiError } from '../shared/api/errors';
import { ErrorState } from '../shared/ui/ErrorState';
import { Loading } from '../shared/ui/Loading';
import { loginPath, useSession } from '../features/auth';

export interface RequireAuthProps {
  children: ReactNode;
}

/**
 * 登录守卫：请求 GET /api/v1/auth/me。
 * - 加载中显示全屏 Loading；401 跳到 /login?next=<当前路径>；
 * - 网络不通时照常进入（离线也要能在「记」页记录），真未登录会在之后的请求里 401 再跳登录；
 * - 其它错误显示 ErrorState（带重试），不误跳登录页。
 */
export function RequireAuth({ children }: RequireAuthProps) {
  const session = useSession();
  const location = useLocation();
  const next = loginPath(location.pathname + location.search);

  if (session.isPending) return <Loading fullscreen />;
  if (session.error !== null) {
    if (isApiError(session.error) && session.error.status === 401) {
      return <Navigate to={next} replace />;
    }
    if (errorCode(session.error) === 'NETWORK_ERROR') return children;
    return (
      <div className="flex min-h-dvh items-center justify-center">
        <ErrorState error={session.error} onRetry={() => void session.refetch()} />
      </div>
    );
  }
  if (!session.data.authenticated) return <Navigate to={next} replace />;
  return children;
}
