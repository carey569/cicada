import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';
import { describe, expect, it } from 'vitest';
import { fail, ok } from '../../../test/envelope';
import { renderRoutes } from '../../../test/render';
import { server } from '../../../test/server';
import { LoginPage } from './LoginPage';

const routes = [
  { path: '/login', element: <LoginPage /> },
  { path: '/', element: <p>首页</p> },
  { path: '/library', element: <p>库</p> },
];

async function submit(password: string): Promise<void> {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText('密码'), password);
  await user.keyboard('{Enter}');
}

describe('LoginPage', () => {
  it('密码输入框自动聚焦，空密码时不能提交', () => {
    renderRoutes(routes, '/login');
    expect(screen.getByLabelText('密码')).toHaveFocus();
    expect(screen.getByRole('button', { name: '登录' })).toBeDisabled();
  });

  it('密码错误时显示提示', async () => {
    server.use(http.post('*/api/v1/auth/login', () => fail('LOGIN_FAILED', 401)));
    renderRoutes(routes, '/login');
    await submit('wrong');
    expect(await screen.findByRole('alert')).toHaveTextContent('密码不正确');
  });

  it('尝试次数太多时显示限流提示', async () => {
    server.use(http.post('*/api/v1/auth/login', () => fail('LOGIN_THROTTLED', 429)));
    renderRoutes(routes, '/login');
    await submit('x');
    expect(await screen.findByRole('alert')).toHaveTextContent('尝试次数太多，请稍后再试');
  });

  it('登录成功后跳回 next', async () => {
    let body: unknown;
    server.use(
      http.post('*/api/v1/auth/login', async ({ request }) => {
        body = await request.json();
        return ok({ expiresAt: '2027-01-06T08:00:00Z' });
      }),
    );
    const { router } = renderRoutes(routes, '/login?next=%2Flibrary');
    await submit('correct horse');
    expect(await screen.findByText('库')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/library');
    expect(body).toEqual({ password: 'correct horse' });
  });

  it('next 是站外地址时跳首页（防开放跳转）', async () => {
    server.use(http.post('*/api/v1/auth/login', () => ok({ expiresAt: '2027-01-06T08:00:00Z' })));
    const { router } = renderRoutes(
      routes,
      `/login?next=${encodeURIComponent('//evil.example/x')}`,
    );
    await submit('pw');
    await waitFor(() => expect(router.state.location.pathname).toBe('/'));
    expect(screen.getByText('首页')).toBeInTheDocument();
  });
});
