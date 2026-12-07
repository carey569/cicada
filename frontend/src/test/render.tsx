import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, type RenderResult } from '@testing-library/react';
import type { ReactNode } from 'react';
import { createMemoryRouter, type RouteObject } from 'react-router';
import { RouterProvider } from 'react-router/dom';

export function createTestQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 0 }, mutations: { retry: false } },
  });
}

export interface RenderRouteResult extends RenderResult {
  router: ReturnType<typeof createMemoryRouter>;
  queryClient: QueryClient;
}

/** 用内存路由渲染若干路由，从 initialPath 开始。 */
export function renderRoutes(
  routes: RouteObject[],
  initialPath: string,
  queryClient = createTestQueryClient(),
): RenderRouteResult {
  const router = createMemoryRouter(routes, { initialEntries: [initialPath] });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...result, router, queryClient };
}

/** 只渲染一个元素（带 QueryClient 和路由上下文）。 */
export function renderWithProviders(ui: ReactNode, initialPath = '/'): RenderRouteResult {
  return renderRoutes([{ path: '*', element: ui }], initialPath);
}
