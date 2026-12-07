import { describe, expect, it } from 'vitest';
import { parsePushPayload } from './push-payload';

describe('parsePushPayload', () => {
  it('按共用约定第 7 节解析提醒推送', () => {
    const payload = parsePushPayload(
      JSON.stringify({
        title: '提醒：给妈妈打电话',
        body: '19:00 · 来自记录 #123',
        url: '/reminders/45',
        tag: 'reminder-45',
        data: { kind: 'reminder', reminderId: '45', fireId: '901' },
        actions: [
          { action: 'complete', title: '完成' },
          { action: 'snooze-10m', title: '10 分钟后' },
        ],
      }),
    );
    expect(payload).toMatchObject({
      title: '提醒：给妈妈打电话',
      url: '/reminders/45',
      tag: 'reminder-45',
      data: { kind: 'reminder', reminderId: '45', fireId: '901' },
    });
    expect(payload.actions).toHaveLength(2);
  });

  it('不合法时显示通用文案；站外地址被替换成首页', () => {
    expect(parsePushPayload('not json').title).toBe('Cicada');
    expect(parsePushPayload(JSON.stringify({ body: '缺标题' })).body).toBe('你有一条新通知');
    expect(parsePushPayload(JSON.stringify({ title: 't', url: 'https://evil.example' })).url).toBe(
      '/',
    );
  });
});
