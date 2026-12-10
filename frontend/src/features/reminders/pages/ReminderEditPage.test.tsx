import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';
import { describe, expect, it } from 'vitest';
import { setUserTimeZone } from '../../../shared/lib/timezone';
import { fail, ok } from '../../../test/envelope';
import { renderRoutes } from '../../../test/render';
import { server } from '../../../test/server';
import { ReminderEditPage } from './ReminderEditPage';

const routes = [
  { path: '/reminders/new', element: <ReminderEditPage /> },
  { path: '/reminders/:reminderId', element: <p>提醒详情</p> },
];

function reminderDto(overrides: Record<string, unknown> = {}) {
  return {
    id: '46',
    title: '周会',
    note: null,
    status: 'active',
    timezone: 'Asia/Shanghai',
    fireAt: '2026-12-14T01:30:00Z',
    rrule: 'FREQ=WEEKLY;BYDAY=MO',
    recurrenceLabel: '每周一 09:30',
    dueAt: '2026-12-14T01:30:00Z',
    nextFireAt: '2026-12-14T01:30:00Z',
    advance: [],
    advanceLabel: null,
    nextNoticeAt: null,
    snoozeUntil: null,
    lastFiredAt: null,
    source: 'manual',
    sourceRecordId: null,
    sourceMessageId: null,
    fireCount: 0,
    createdAt: '2026-12-07T08:00:00Z',
    updatedAt: '2026-12-07T08:00:00Z',
    ...overrides,
  };
}

async function fillForm(): Promise<void> {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText('标题'), '周会');
  const time = screen.getByLabelText('时间');
  await user.clear(time);
  await user.type(time, '2026-12-14T09:30');
  await user.selectOptions(screen.getByLabelText('重复'), 'weekly');
  await user.click(screen.getByRole('button', { name: '创建提醒' }));
}

describe('ReminderEditPage', () => {
  it('按提醒时区提交带时区的时间和重复规则，成功后进入详情', async () => {
    setUserTimeZone('Asia/Shanghai');
    let body: unknown;
    server.use(
      http.post('*/api/v1/reminders', async ({ request }) => {
        body = await request.json();
        return ok(reminderDto(), 201);
      }),
    );
    const { router } = renderRoutes(routes, '/reminders/new');
    await fillForm();
    expect(await screen.findByText('提醒详情')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/reminders/46');
    expect(body).toEqual({
      title: '周会',
      note: null,
      fireAt: '2026-12-14T09:30:00+08:00',
      rrule: 'FREQ=WEEKLY;BYDAY=MO',
      advance: [],
      timezone: 'Asia/Shanghai',
    });
    setUserTimeZone(undefined);
  });

  it('勾选提前提醒后一起提交，从早到晚排列', async () => {
    setUserTimeZone('Asia/Shanghai');
    let body: unknown;
    server.use(
      http.post('*/api/v1/reminders', async ({ request }) => {
        body = await request.json();
        return ok(reminderDto(), 201);
      }),
    );
    renderRoutes(routes, '/reminders/new');
    const user = userEvent.setup();
    await user.click(screen.getByRole('checkbox', { name: '提前 1 周' }));
    await user.click(screen.getByRole('checkbox', { name: '提前 30 天' }));
    await fillForm();
    expect(await screen.findByText('提醒详情')).toBeInTheDocument();
    expect(body).toMatchObject({ advance: ['P30D', 'P7D'] });
    setUserTimeZone(undefined);
  });

  it('REMINDER_IN_PAST 显示在时间字段下方', async () => {
    server.use(http.post('*/api/v1/reminders', () => fail('REMINDER_IN_PAST', 400)));
    renderRoutes(routes, '/reminders/new');
    await fillForm();
    const error = await screen.findByText('这个时间已经过了');
    expect(screen.getByLabelText('时间')).toHaveAttribute('aria-describedby', error.id);
  });

  it('REMINDER_INVALID_RRULE 显示后端给出的原因', async () => {
    server.use(
      http.post('*/api/v1/reminders', () =>
        fail('REMINDER_INVALID_RRULE', 400, '间隔不能小于 1 分钟'),
      ),
    );
    renderRoutes(routes, '/reminders/new');
    await fillForm();
    expect(await screen.findByText('重复规则无效：间隔不能小于 1 分钟')).toBeInTheDocument();
  });

  it('标题为空时提示必填，不提交', async () => {
    const user = userEvent.setup();
    renderRoutes(routes, '/reminders/new');
    await user.click(screen.getByRole('button', { name: '创建提醒' }));
    expect(await screen.findByText('请填写标题')).toBeInTheDocument();
  });
});
