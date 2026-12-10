import { describe, expect, it } from 'vitest';
import type { ChatTurn, PendingTurn } from '../model';
import { chatReducer, initialChatState } from './chat-reducer';
import { toDisplayTurns } from './display-turns';

function serverTurn(id: string, status: ChatTurn['status'], answer = ''): ChatTurn {
  return {
    id,
    status,
    userText: `问题 ${id}`,
    answer,
    citations: [],
    reminders: [],
    error: undefined,
    startedAt: new Date('2026-12-07T10:00:00Z'),
    pendingApprovals: [],
  };
}

function pendingWith(
  turnId: string | undefined,
  text: string,
  status: PendingTurn['answer']['status'],
): PendingTurn {
  return {
    localId: 'local',
    userText: '新问题',
    answer: {
      turnId,
      text,
      thinking: false,
      tools: [],
      approvals: [],
      citations: [],
      reminders: [],
      status,
      error: undefined,
    },
  };
}

describe('chatReducer', () => {
  it('按事件累积回答：工具状态、文字、引用去重、完成', () => {
    let state = chatReducer(initialChatState, { type: 'start', localId: 'l', userText: '问' });
    state = chatReducer(state, {
      type: 'event',
      event: { type: 'turn', conversationId: 'c', turnId: 't1' },
    });
    state = chatReducer(state, { type: 'event', event: { type: 'thinking' } });
    state = chatReducer(state, {
      type: 'event',
      event: {
        type: 'tool_start',
        callId: 'k',
        name: 'search_records',
        label: '正在检索记录：跑步',
      },
    });
    state = chatReducer(state, {
      type: 'event',
      event: { type: 'tool_end', callId: 'k', name: 'search_records', ok: true },
    });
    state = chatReducer(state, { type: 'text', delta: '你跑了' });
    const citation = {
      type: 'citation' as const,
      recordId: '1',
      kind: 'text',
      title: 't',
      snippet: 's',
      createdAt: new Date(),
    };
    state = chatReducer(state, { type: 'event', event: citation });
    state = chatReducer(state, { type: 'event', event: citation });
    state = chatReducer(state, { type: 'finish', status: 'done' });
    // 完成之后到达的文字被忽略
    state = chatReducer(state, { type: 'text', delta: '多余' });
    expect(state.pending?.answer).toMatchObject({
      turnId: 't1',
      text: '你跑了',
      thinking: false,
      status: 'done',
      tools: [{ callId: 'k', ok: true }],
    });
    expect(state.pending?.answer.citations).toHaveLength(1);
  });

  it('停止之后保留已有文字', () => {
    let state = chatReducer(initialChatState, { type: 'start', localId: 'l', userText: '问' });
    state = chatReducer(state, { type: 'text', delta: '一半' });
    state = chatReducer(state, { type: 'finish', status: 'stopped' });
    state = chatReducer(state, { type: 'fail', error: { code: 'ABORTED', message: '已取消' } });
    expect(state.pending?.answer).toMatchObject({ text: '一半', status: 'stopped' });
  });
});

describe('toDisplayTurns', () => {
  it('服务端已有同一轮且已完成时以服务端为准', () => {
    const turns = toDisplayTurns(
      [serverTurn('t1', 'completed', '最终回答')],
      pendingWith('t1', '本地', 'done'),
    );
    expect(turns).toHaveLength(1);
    expect(turns[0]).toMatchObject({ text: '最终回答', status: 'done', isLocal: false });
  });

  it('服务端那一轮还在生成时显示本地内容；没有对应轮次时追加在最后', () => {
    expect(
      toDisplayTurns([serverTurn('t1', 'running')], pendingWith('t1', '生成中', 'streaming'))[0],
    ).toMatchObject({ text: '生成中', isLocal: true });
    const appended = toDisplayTurns(
      [serverTurn('t0', 'completed', '旧')],
      pendingWith(undefined, '', 'streaming'),
    );
    expect(appended.map((t) => t.isLocal)).toEqual([false, true]);
  });

  it('被停止且服务端没有保存文字时保留本地已收到的文字', () => {
    const [turn] = toDisplayTurns(
      [serverTurn('t1', 'cancelled')],
      pendingWith('t1', '一半', 'stopped'),
    );
    expect(turn).toMatchObject({ text: '一半', status: 'stopped' });
  });

  it('按轮次 id 去重', () => {
    expect(
      toDisplayTurns([serverTurn('a', 'completed'), serverTurn('a', 'completed')], undefined),
    ).toHaveLength(1);
  });
});
