import { ApiError, CLIENT_ERROR } from './api-error';
import { buildUrl, toNetworkError, unwrap } from './client';
import { CSRF_HEADER, CSRF_VALUE } from './csrf';

/*
 * 对话的 SSE 流。接口是 POST，浏览器的 EventSource 只支持 GET，所以用 fetch + ReadableStream 自己解析。
 * 这里只做通用的 SSE 解析，产出「事件名 + 已解析的 JSON」；事件的业务类型和校验在 features/chat/api.ts。
 */

export interface SseMessage {
  /** 没有 event 字段时为 'message' */
  event: string;
  /** data 行拼接后 JSON.parse 的结果 */
  data: unknown;
}

/**
 * 增量 SSE 解析器：
 * - 缓冲未完成的行；按 \n 切行，去掉行尾的 \r（兼容 \r\n）；
 * - 空行表示一条消息结束；以 : 开头的是注释（服务端心跳），忽略；
 * - event: 设置事件名；多个 data: 行用 \n 拼接；id:、retry: 忽略（不做自动重连）；
 * - 字段名后的第一个空格去掉；data 不是合法 JSON 时抛 STREAM_INTERRUPTED。
 */
export class SseParser {
  private buffer = '';
  private eventName = '';
  private dataLines: string[] = [];

  /** 喂入一段已解码的文本，返回其中完整的消息。 */
  push(chunk: string): SseMessage[] {
    this.buffer += chunk;
    const messages: SseMessage[] = [];
    let newline = this.buffer.indexOf('\n');
    while (newline !== -1) {
      const line = this.buffer.slice(0, newline);
      this.buffer = this.buffer.slice(newline + 1);
      const message = this.processLine(line.endsWith('\r') ? line.slice(0, -1) : line);
      if (message) messages.push(message);
      newline = this.buffer.indexOf('\n');
    }
    return messages;
  }

  /** 流结束时调用：处理最后一行没有换行、或最后一条消息缺少结尾空行的情况。 */
  flush(): SseMessage[] {
    const messages: SseMessage[] = [];
    if (this.buffer !== '') {
      const line = this.buffer.endsWith('\r') ? this.buffer.slice(0, -1) : this.buffer;
      this.buffer = '';
      const message = this.processLine(line);
      if (message) messages.push(message);
    }
    const last = this.dispatch();
    if (last) messages.push(last);
    return messages;
  }

  private processLine(line: string): SseMessage | undefined {
    if (line === '') return this.dispatch();
    if (line.startsWith(':')) return undefined;
    const colon = line.indexOf(':');
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? '' : line.slice(colon + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'event') {
      this.eventName = value;
    } else if (field === 'data') {
      this.dataLines.push(value);
    }
    return undefined;
  }

  private dispatch(): SseMessage | undefined {
    if (this.dataLines.length === 0) {
      this.eventName = '';
      return undefined;
    }
    const raw = this.dataLines.join('\n');
    const event = this.eventName === '' ? 'message' : this.eventName;
    this.eventName = '';
    this.dataLines = [];
    let data: unknown;
    try {
      data = JSON.parse(raw);
    } catch {
      throw new ApiError(CLIENT_ERROR.STREAM_INTERRUPTED, '连接中断', 0);
    }
    return { event, data };
  }
}

export interface EventStreamOptions {
  idempotencyKey?: string;
}

/**
 * POST 一个请求并以 SSE 读取响应。
 * - 流开始之前的错误（参数错误、会话不存在、未登录）是普通的统一响应体，按 ApiError 抛出；
 * - 服务端的 error 事件同样转成 ApiError 抛出（code、message、requestId 与统一响应体一致）；
 * - 用户取消（signal）时抛 ABORTED，连接断开时抛 NETWORK_ERROR。
 */
export async function* postEventStream(
  path: string,
  body: unknown,
  signal: AbortSignal,
  options: EventStreamOptions = {},
): AsyncGenerator<SseMessage, void, undefined> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    [CSRF_HEADER]: CSRF_VALUE,
  };
  if (options.idempotencyKey !== undefined) headers['Idempotency-Key'] = options.idempotencyKey;

  let response: Response;
  try {
    response = await fetch(buildUrl(path), {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
      credentials: 'same-origin',
      signal,
    });
  } catch (err) {
    throw toNetworkError(err, signal);
  }

  if (!(response.headers.get('Content-Type') ?? '').startsWith('text/event-stream')) {
    try {
      await unwrap<unknown>(response);
    } catch (err) {
      throw toNetworkError(err, signal);
    }
    // 状态 200 却不是事件流：按中断处理
    throw new ApiError(CLIENT_ERROR.STREAM_INTERRUPTED, '连接中断', response.status);
  }
  if (!response.body) {
    throw new ApiError(CLIENT_ERROR.STREAM_INTERRUPTED, '连接中断', response.status);
  }

  const reader = response.body.getReader();
  // 中文是多字节字符，可能被切在两个数据块之间，必须用 stream 模式解码
  const decoder = new TextDecoder('utf-8');
  const parser = new SseParser();
  let finished = false;
  try {
    for (;;) {
      let chunk: ReadableStreamReadResult<Uint8Array>;
      try {
        chunk = await reader.read();
      } catch (err) {
        throw toNetworkError(err, signal);
      }
      if (chunk.done) break;
      for (const message of parser.push(decoder.decode(chunk.value, { stream: true }))) {
        yield* emit(message);
      }
    }
    for (const message of parser.push(decoder.decode())) yield* emit(message);
    for (const message of parser.flush()) yield* emit(message);
    finished = true;
  } finally {
    if (!finished) {
      // 调用方提前结束（停止生成）或出错：关闭连接
      await reader.cancel().catch(() => undefined);
    }
    reader.releaseLock();
  }
}

function* emit(message: SseMessage): Generator<SseMessage, void, undefined> {
  if (message.event === 'error') throw toStreamError(message.data);
  yield message;
}

function toStreamError(data: unknown): ApiError {
  if (typeof data === 'object' && data !== null) {
    const code = 'code' in data && typeof data.code === 'string' ? data.code : 'INTERNAL';
    const message =
      'message' in data && typeof data.message === 'string' ? data.message : '系统繁忙';
    const requestId =
      'requestId' in data && typeof data.requestId === 'string' ? data.requestId : undefined;
    return new ApiError(code, message, 200, requestId);
  }
  return new ApiError('INTERNAL', '系统繁忙', 200);
}
