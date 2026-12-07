import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { fail } from '../../test/envelope';
import { server } from '../../test/server';
import { ApiError } from './api-error';
import { postEventStream, SseParser, type SseMessage } from './stream';

const encoder = new TextEncoder();

/** 把若干字节块组成一个响应流；error 为真时最后让流出错（模拟断网）。 */
function streamOf(chunks: Uint8Array[], error = false): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk);
      if (error) controller.error(new TypeError('network'));
      else controller.close();
    },
  });
}

function sseResponse(body: ReadableStream<Uint8Array>) {
  return new HttpResponse(body, { headers: { 'Content-Type': 'text/event-stream' } });
}

async function collect(signal = new AbortController().signal): Promise<SseMessage[]> {
  const messages: SseMessage[] = [];
  for await (const message of postEventStream('/api/v1/stream', { text: 'hi' }, signal)) {
    messages.push(message);
  }
  return messages;
}

async function collectError(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (err) {
    if (err instanceof ApiError) return err;
    throw err;
  }
  throw new Error('应该抛出 ApiError');
}

describe('SseParser', () => {
  it('数据块在一行中间断开时，等这一行完整后再解析', () => {
    const parser = new SseParser();
    expect(parser.push('event: te')).toEqual([]);
    expect(parser.push('xt\ndata: {"delta":"你')).toEqual([]);
    expect(parser.push('好"}\n\n')).toEqual([{ event: 'text', data: { delta: '你好' } }]);
  });

  it('一个数据块里有多条消息', () => {
    const parser = new SseParser();
    const messages = parser.push(
      'event: turn\ndata: {"turnId":"1"}\n\nevent: thinking\ndata: {}\n\nevent: text\ndata: {"delta":"a"}\n\n',
    );
    expect(messages.map((m) => m.event)).toEqual(['turn', 'thinking', 'text']);
  });

  it('兼容 \\r\\n 换行、忽略注释行（心跳）、拼接多行 data', () => {
    const parser = new SseParser();
    const messages = parser.push(
      ': ping\r\n\r\nevent: text\r\ndata: {"delta":\r\ndata: "x"}\r\n\r\n',
    );
    expect(messages).toEqual([{ event: 'text', data: { delta: 'x' } }]);
  });

  it('没有 event 字段时事件名是 message；id、retry 被忽略', () => {
    const parser = new SseParser();
    expect(parser.push('id: 7\nretry: 1000\ndata: {"a":1}\n\n')).toEqual([
      { event: 'message', data: { a: 1 } },
    ]);
  });

  it('data 不是合法 JSON 时抛 STREAM_INTERRUPTED', () => {
    const parser = new SseParser();
    expect(() => parser.push('event: text\ndata: {oops\n\n')).toThrowError(
      expect.objectContaining({ code: 'STREAM_INTERRUPTED' }),
    );
  });

  it('flush 处理最后一条缺少结尾空行的消息', () => {
    const parser = new SseParser();
    expect(parser.push('event: done\ndata: {"messageId":"9"}')).toEqual([]);
    expect(parser.flush()).toEqual([{ event: 'done', data: { messageId: '9' } }]);
  });
});

describe('postEventStream', () => {
  it('中文字符被切在两个数据块之间也能正确解码', async () => {
    const bytes = encoder.encode('event: text\ndata: {"delta":"跑步"}\n\n');
    // 「跑」是 3 个字节，从中间切开
    const cut = bytes.indexOf(0xe8) + 1;
    server.use(
      http.post('*/api/v1/stream', () =>
        sseResponse(streamOf([bytes.slice(0, cut), bytes.slice(cut)])),
      ),
    );
    expect(await collect()).toEqual([{ event: 'text', data: { delta: '跑步' } }]);
  });

  it('请求带上 CSRF 头和 Accept: text/event-stream', async () => {
    let headers: Headers | undefined;
    server.use(
      http.post('*/api/v1/stream', ({ request }) => {
        headers = request.headers;
        return sseResponse(streamOf([encoder.encode('data: {}\n\n')]));
      }),
    );
    await collect();
    expect(headers?.get('X-Cicada-Csrf')).toBe('1');
    expect(headers?.get('Accept')).toBe('text/event-stream');
  });

  it('服务端的 error 事件转成 ApiError（带 code 和 requestId）', async () => {
    server.use(
      http.post('*/api/v1/stream', () =>
        sseResponse(
          streamOf([
            encoder.encode('event: text\ndata: {"delta":"半截"}\n\n'),
            encoder.encode(
              'event: error\ndata: {"code":"MODEL_UNAVAILABLE","message":"模型不可用","requestId":"req_9"}\n\n',
            ),
          ]),
        ),
      ),
    );
    const received: SseMessage[] = [];
    const error = await collectError(
      (async () => {
        for await (const message of postEventStream(
          '/api/v1/stream',
          {},
          new AbortController().signal,
        )) {
          received.push(message);
        }
      })(),
    );
    expect(received).toHaveLength(1);
    expect(error.code).toBe('MODEL_UNAVAILABLE');
    expect(error.requestId).toBe('req_9');
  });

  it('流开始之前的错误是统一响应体，按 ApiError 抛出', async () => {
    server.use(http.post('*/api/v1/stream', () => fail('TURN_IN_PROGRESS', 409, '上一轮还没结束')));
    const error = await collectError(collect());
    expect(error.code).toBe('TURN_IN_PROGRESS');
    expect(error.status).toBe(409);
  });

  it('流在中途断开时抛 NETWORK_ERROR', async () => {
    server.use(
      http.post('*/api/v1/stream', () =>
        sseResponse(streamOf([encoder.encode('event: text\ndata: {"delta":"a"}\n\n')], true)),
      ),
    );
    const error = await collectError(collect());
    expect(error.code).toBe('NETWORK_ERROR');
  });

  it('用户取消时抛 ABORTED', async () => {
    const controller = new AbortController();
    server.use(
      http.post('*/api/v1/stream', () =>
        sseResponse(
          new ReadableStream({
            start(stream) {
              stream.enqueue(encoder.encode('event: text\ndata: {"delta":"a"}\n\n'));
              // 不关闭：模拟还在生成
            },
          }),
        ),
      ),
    );
    const error = await collectError(
      (async () => {
        for await (const message of postEventStream('/api/v1/stream', {}, controller.signal)) {
          if (message.event === 'text') controller.abort();
        }
      })(),
    );
    expect(error.code).toBe('ABORTED');
  });
});
