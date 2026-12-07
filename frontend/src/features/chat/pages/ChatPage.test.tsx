import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';
import { describe, expect, it } from 'vitest';
import { fail, ok } from '../../../test/envelope';
import { renderRoutes } from '../../../test/render';
import { server } from '../../../test/server';
import { controlledEventStream } from '../../../test/sse';
import { ChatPage } from './ChatPage';

const routes = [{ path: '/chat/:conversationId?', element: <ChatPage /> }];

const conversation = {
  id: '17',
  title: '跑步',
  model: { provider: 'deepseek', name: 'deepseek-flash' },
  createdAt: '2026-12-07T13:05:00Z',
  lastTurnAt: null,
};

function detail(turns: unknown[]) {
  return { ...conversation, turns, hasMoreTurns: false };
}

function turn(status: string, answer: string, extra: Record<string, unknown> = {}) {
  return {
    id: 't1',
    status,
    userText: '我上周跑了几次？',
    answer,
    tools: [],
    citations: [],
    reminders: [],
    error: null,
    startedAt: '2026-12-07T13:05:01Z',
    finishedAt: null,
    ...extra,
  };
}

const citation = {
  recordId: '123',
  kind: 'text',
  title: '周六跑步',
  snippet: '滨江跑了 5 公里',
  createdAt: '2026-12-05T08:00:00Z',
};

describe('ChatPage', () => {
  it('新对话：先创建会话，再依次显示思考中、工具状态、文字、引用卡片和提醒卡片', async () => {
    const user = userEvent.setup();
    const sse = controlledEventStream();
    let finished = false;
    server.use(
      http.post('*/api/v1/conversations', () => ok(conversation, 201)),
      http.get('*/api/v1/conversations/17', () =>
        ok(
          detail(
            finished
              ? [turn('completed', '你上周跑了 1 次 [#123]。', { citations: [citation] })]
              : [],
          ),
        ),
      ),
      http.post('*/api/v1/conversations/17/messages', () => sse.response()),
    );
    const { router } = renderRoutes(routes, '/chat');

    expect(screen.getByRole('button', { name: '我最近记了哪些想法？' })).toBeInTheDocument();
    await user.type(screen.getByRole('textbox', { name: '问题' }), '我上周跑了几次？');
    await user.click(screen.getByRole('button', { name: '发送' }));

    expect(await screen.findByText('我上周跑了几次？')).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.pathname).toBe('/chat/17'));

    sse.send('turn', { conversationId: '17', turnId: 't1' });
    sse.send('thinking', {});
    expect(await screen.findByText('思考中…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '停止生成' })).toBeInTheDocument();

    sse.send('tool_start', { callId: 'c1', name: 'search_records', label: '正在检索记录：跑步' });
    expect(await screen.findByText('正在检索记录：跑步')).toBeInTheDocument();
    sse.send('tool_end', { callId: 'c1', name: 'search_records', ok: true });
    expect(await screen.findByLabelText('完成')).toBeInTheDocument();

    sse.send('text', { delta: '你上周跑了 1 次 ' });
    sse.send('text', { delta: '[#123]。' });
    sse.send('citation', citation);
    expect(await screen.findByRole('link', { name: '引用记录 #123：周六跑步' })).toHaveAttribute(
      'href',
      '/library/123',
    );
    expect(screen.getByText('滨江跑了 5 公里')).toBeInTheDocument();

    sse.send('reminder', {
      reminderId: '45',
      title: '周五跑步',
      nextFireAt: '2026-12-11T11:00:00Z',
      rrule: null,
    });
    expect(await screen.findByText('周五跑步')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /已设提醒/ })).toHaveAttribute('href', '/reminders/45');

    finished = true;
    sse.send('done', {
      messageId: 'm1',
      usage: { inputTokens: 10, cacheHitTokens: 5, outputTokens: 20 },
    });
    sse.close();
    expect(await screen.findByRole('button', { name: '发送' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '停止生成' })).not.toBeInTheDocument();
    // 以服务端会话日志为准
    expect(await screen.findByText(/你上周跑了 1 次/)).toBeInTheDocument();
  });

  it('点「停止」后调用取消接口，保留已收到的文字', async () => {
    const user = userEvent.setup();
    const sse = controlledEventStream();
    let cancelled = false;
    server.use(
      http.get('*/api/v1/conversations/17', () =>
        ok(detail(cancelled ? [turn('cancelled', '')] : [])),
      ),
      http.post('*/api/v1/conversations/17/messages', () => sse.response()),
      http.post('*/api/v1/conversations/17/turns/t1/cancel', () => {
        cancelled = true;
        return ok(null);
      }),
    );
    renderRoutes(routes, '/chat/17');
    await user.type(await screen.findByRole('textbox', { name: '问题' }), '讲个长故事');
    await user.click(screen.getByRole('button', { name: '发送' }));

    sse.send('turn', { conversationId: '17', turnId: 't1' });
    sse.send('text', { delta: '从前有座山，' });
    expect(await screen.findByText('从前有座山，')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '停止生成' }));
    await waitFor(() => expect(cancelled).toBe(true));
    expect(await screen.findByText('已停止')).toBeInTheDocument();
    expect(screen.getByText('从前有座山，')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '发送' })).toBeInTheDocument();
  });

  it('error 事件显示错误提示；模型不可用时引导新建对话', async () => {
    const user = userEvent.setup();
    const sse = controlledEventStream();
    server.use(
      http.get('*/api/v1/conversations/17', () => ok(detail([]))),
      http.post('*/api/v1/conversations/17/messages', () => sse.response()),
    );
    renderRoutes(routes, '/chat/17');
    await user.type(await screen.findByRole('textbox', { name: '问题' }), '你好');
    await user.click(screen.getByRole('button', { name: '发送' }));
    sse.send('turn', { conversationId: '17', turnId: 't1' });
    sse.send('error', { code: 'MODEL_UNAVAILABLE', message: 'upstream 503', requestId: 'req_7' });
    sse.close();

    expect(await screen.findByRole('alert')).toHaveTextContent('模型服务暂时不可用，请稍后再试');
    expect(screen.getByRole('button', { name: '新建对话' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument();
  });

  it('上一个问题还在回答中时显示对应提示', async () => {
    const user = userEvent.setup();
    server.use(
      http.get('*/api/v1/conversations/17', () => ok(detail([]))),
      http.post('*/api/v1/conversations/17/messages', () => fail('TURN_IN_PROGRESS', 409)),
    );
    renderRoutes(routes, '/chat/17');
    await user.type(await screen.findByRole('textbox', { name: '问题' }), '再问一个');
    await user.click(screen.getByRole('button', { name: '发送' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('上一个问题还在回答中');
  });

  it('「就这条记录提问」带来的内容预填进输入框', async () => {
    renderRoutes(routes, `/chat?prefill=${encodeURIComponent('关于这条记录 [#5]：')}`);
    expect(await screen.findByRole('textbox', { name: '问题' })).toHaveValue('关于这条记录 [#5]：');
  });
});
