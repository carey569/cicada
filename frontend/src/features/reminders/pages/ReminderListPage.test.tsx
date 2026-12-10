import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';
import { describe, expect, it } from 'vitest';
import { ok } from '../../../test/envelope';
import { renderRoutes } from '../../../test/render';
import { server } from '../../../test/server';
import { ReminderListPage } from './ReminderListPage';

function reminder(id: string, title: string, status: string, rrule: string | null = null) {
  return {
    id,
    title,
    note: null,
    status,
    timezone: 'Asia/Shanghai',
    fireAt: '2026-12-08T11:00:00Z',
    rrule,
    recurrenceLabel: rrule === null ? null : '每周一 08:30',
    dueAt: '2026-12-08T11:00:00Z',
    nextFireAt: status === 'active' ? '2026-12-08T11:00:00Z' : null,
    advance: rrule === null ? [] : ['P1D'],
    advanceLabel: rrule === null ? null : '提前 1 天',
    nextNoticeAt: null,
    snoozeUntil: null,
    lastFiredAt: null,
    source: 'manual',
    sourceRecordId: null,
    sourceMessageId: null,
    fireCount: 0,
    createdAt: '2026-12-07T08:00:00Z',
    updatedAt: '2026-12-07T08:00:00Z',
  };
}

const groups: Record<string, unknown[]> = {
  attention: [reminder('1', '给妈妈打电话', 'fired'), reminder('2', '交水费', 'missed')],
  upcoming: [reminder('3', '交周报', 'active')],
  recurring: [reminder('4', '例会', 'active', 'FREQ=WEEKLY;BYDAY=MO')],
  history: [reminder('5', '体检', 'done')],
};

describe('ReminderListPage', () => {
  it('按状态分组；推迟面板提供预设选项，选择后带上 option 提交', async () => {
    const user = userEvent.setup();
    let snoozeBody: unknown;
    server.use(
      http.get('*/api/v1/reminders', ({ request }) => {
        const group = new URL(request.url).searchParams.get('group') ?? '';
        const items = groups[group] ?? [];
        return ok({ items, total: items.length, page: 1, pageSize: 20 });
      }),
      http.post('*/api/v1/reminders/1/snooze', async ({ request }) => {
        snoozeBody = await request.json();
        return ok(reminder('1', '给妈妈打电话', 'active'));
      }),
    );
    renderRoutes([{ path: '/reminders', element: <ReminderListPage /> }], '/reminders');

    const pending = await screen.findByRole('region', { name: '待处理' });
    expect(within(pending).getByText('给妈妈打电话')).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: '已错过' })).getByText('交水费'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: '即将到来' })).getByText('交周报'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: '重复' })).getByText(/每周一 08:30.*提前 1 天/),
    ).toBeInTheDocument();
    // 已完成默认折叠
    expect(screen.getByRole('button', { name: /已完成（1）/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(screen.queryByText('体检')).not.toBeInTheDocument();

    await user.click(within(pending).getByRole('button', { name: '推迟' }));
    const sheet = await screen.findByRole('dialog', { name: '推迟到' });
    for (const label of ['10 分钟后', '1 小时后', '今晚 20:00', '明天 9:00', '选择时间…']) {
      expect(within(sheet).getByRole('button', { name: label })).toBeInTheDocument();
    }
    await user.click(within(sheet).getByRole('button', { name: '明天 9:00' }));
    await waitFor(() => expect(snoozeBody).toEqual({ option: 'tomorrow-morning' }));
  });

  it('没有提醒时显示引导文案', async () => {
    server.use(
      http.get('*/api/v1/reminders', () => ok({ items: [], total: 0, page: 1, pageSize: 20 })),
    );
    renderRoutes([{ path: '/reminders', element: <ReminderListPage /> }], '/reminders');
    expect(await screen.findByText(/没有提醒/)).toBeInTheDocument();
  });
});
