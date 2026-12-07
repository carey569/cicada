import { isRouteErrorResponse, useRouteError } from 'react-router';
import { isApiError } from '../shared/api/errors';
import { Button } from '../shared/ui/Button';
import { ErrorState } from '../shared/ui/ErrorState';
import { NotFoundPage } from '../shared/ui/NotFoundPage';

/** 路由级错误边界：渲染错误只影响当前页，底部导航仍可用。 */
export function RouteErrorPage() {
  const error = useRouteError();
  if (isRouteErrorResponse(error) && error.status === 404) return <NotFoundPage />;
  return (
    <ErrorState
      error={error}
      message={isApiError(error) ? undefined : '页面出错了，请重新加载'}
      action={
        <Button variant="primary" onClick={() => window.location.reload()}>
          重新加载
        </Button>
      }
    />
  );
}
