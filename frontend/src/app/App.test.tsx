import { render, screen } from '@testing-library/react';
import { http } from 'msw';
import { describe, expect, it } from 'vitest';
import { fail } from '../test/envelope';
import { server } from '../test/server';
import { App } from './App';

describe('App', () => {
  it('未登录时打开首页会跳到登录页', async () => {
    server.use(http.get('*/api/v1/auth/me', () => fail('UNAUTHENTICATED', 401)));
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Cicada' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '登录' })).toBeInTheDocument();
  });
});
