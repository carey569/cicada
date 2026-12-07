import { describe, expect, it } from 'vitest';
import { parseChatEvent } from './api';

describe('parseChatEvent', () => {
  it('按事件名解析合法的数据', () => {
    expect(parseChatEvent({ event: 'turn', data: { conversationId: '17', turnId: '88' } })).toEqual(
      {
        type: 'turn',
        conversationId: '17',
        turnId: '88',
      },
    );
    expect(parseChatEvent({ event: 'thinking', data: {} })).toEqual({ type: 'thinking' });
    expect(
      parseChatEvent({
        event: 'tool_end',
        data: { callId: 'c', name: 'search_records', ok: false },
      }),
    ).toEqual({ type: 'tool_end', callId: 'c', name: 'search_records', ok: false });
    const citation = parseChatEvent({
      event: 'citation',
      data: {
        recordId: '1',
        kind: 'text',
        title: 't',
        snippet: 's',
        createdAt: '2026-12-01T00:00:00Z',
      },
    });
    expect(citation).toMatchObject({ type: 'citation', recordId: '1' });
    expect(
      parseChatEvent({
        event: 'reminder',
        data: { reminderId: '45', title: 't', nextFireAt: '2026-12-08T01:00:00Z', rrule: null },
      }),
    ).toMatchObject({ type: 'reminder', reminderId: '45', rrule: undefined });
  });

  it('done 的 messageId 可以是 null（这一轮没有生成助手消息）', () => {
    expect(
      parseChatEvent({
        event: 'done',
        data: { messageId: null, usage: { inputTokens: 1, cacheHitTokens: 0, outputTokens: 0 } },
      }),
    ).toMatchObject({ type: 'done', messageId: null });
  });

  it('缺字段时报错', () => {
    expect(() => parseChatEvent({ event: 'text', data: {} })).toThrow();
    expect(() => parseChatEvent({ event: 'done', data: { messageId: 'm' } })).toThrow();
  });

  it('未知事件名被忽略（向前兼容）', () => {
    expect(parseChatEvent({ event: 'approval', data: {} })).toBeUndefined();
  });
});
