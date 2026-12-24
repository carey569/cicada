import { z } from 'zod';
import { config } from '../config';
import { ApiError, CLIENT_ERROR } from './api-error';
import { CSRF_HEADER, CSRF_VALUE } from './csrf';

export { ApiError, isApiError } from './api-error';

/*
 * 统一请求层。普通请求、上传、下载都从这里发出；对话的 SSE 流在 stream.ts。
 * 本文件也会被 Service Worker 引入，所以模块顶层不访问 window、document。
 */

const DEFAULT_TIMEOUT_MS = 15_000;
const DEFAULT_UPLOAD_TIMEOUT_MS = 600_000;
const DEFAULT_DOWNLOAD_TIMEOUT_MS = 600_000;

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

type QueryValue = string | number | boolean | null | undefined | ReadonlyArray<string | number>;
export type QueryParams = Readonly<Record<string, QueryValue>>;

export interface RequestOptions {
  method?: Method;
  body?: unknown;
  query?: QueryParams;
  signal?: AbortSignal;
  /** 默认 15 秒 */
  timeoutMs?: number;
  /** 只用于创建类请求 */
  idempotencyKey?: string;
}

const envelopeSchema = z.object({
  code: z.string(),
  message: z.string(),
  data: z.unknown(),
  requestId: z.string().nullish(),
});

interface Envelope {
  code: string;
  message: string;
  data: unknown;
  requestId: string | undefined;
}

let unauthorizedHandler: (() => void) | undefined;

/** 由 app/providers.tsx 注册；Service Worker 中不注册，401 时只抛错。 */
export function setUnauthorizedHandler(handler: (() => void) | undefined): void {
  unauthorizedHandler = handler;
}

/** 拼接基础地址和查询参数。数组参数按重复的键展开（kind=text&kind=audio）。 */
export function buildUrl(path: string, query?: QueryParams): string {
  const origin = config.apiBaseUrl === '' ? globalThis.location.origin : config.apiBaseUrl;
  const url = new URL(origin + path);
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null || value === '') continue;
      if (Array.isArray(value)) {
        for (const item of value) url.searchParams.append(key, String(item));
      } else {
        url.searchParams.append(key, String(value));
      }
    }
  }
  return url.toString();
}

/** 普通 JSON 请求：解开统一响应体，code !== 'OK' 时抛出 ApiError。 */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const {
    method = 'GET',
    body,
    query,
    signal,
    timeoutMs = DEFAULT_TIMEOUT_MS,
    idempotencyKey,
  } = options;
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (method !== 'GET') headers[CSRF_HEADER] = CSRF_VALUE;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (idempotencyKey !== undefined) headers['Idempotency-Key'] = idempotencyKey;

  const guard = createAbortGuard(signal, timeoutMs);
  try {
    const response = await fetch(buildUrl(path, query), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
      signal: guard.signal,
    });
    return await unwrap<T>(response);
  } catch (err) {
    throw toNetworkError(err, signal, guard.timedOut());
  } finally {
    guard.dispose();
  }
}

/** 解开统一响应体；401 时调用注册的处理函数（登录接口的「密码不正确」除外）。 */
export async function unwrap<T>(response: Response): Promise<T> {
  const envelope = await parseEnvelope(response);
  if (response.status === 401 && envelope.code !== 'LOGIN_FAILED') {
    unauthorizedHandler?.();
  }
  if (!response.ok || envelope.code !== 'OK') {
    throw new ApiError(
      envelope.code,
      envelope.message,
      response.status,
      envelope.requestId,
      envelope.data,
    );
  }
  // 响应体的具体类型由各功能 api.ts 的 DTO 声明（与后端 OpenAPI 一致）；这里是唯一的类型边界。
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion -- 统一响应体解包的类型边界，见上
  return envelope.data as T;
}

async function parseEnvelope(response: Response): Promise<Envelope> {
  // 读取响应体时被取消或超时会抛出异常，由调用方统一转换
  const text = await response.text();
  let parsed: unknown;
  try {
    parsed = text === '' ? undefined : JSON.parse(text);
  } catch {
    parsed = undefined;
  }
  const result = envelopeSchema.safeParse(parsed);
  if (result.success) {
    return {
      code: result.data.code,
      message: result.data.message,
      data: result.data.data,
      requestId: result.data.requestId ?? undefined,
    };
  }
  // 不是统一响应体（例如反向代理返回的 502 页面）：按 HTTP 状态构造
  return {
    code: statusToCode(response.status),
    message: response.statusText === '' ? '响应格式错误' : response.statusText,
    data: null,
    requestId: undefined,
  };
}

function statusToCode(status: number): string {
  switch (status) {
    case 400:
      return 'INVALID_ARGUMENT';
    case 401:
      return 'UNAUTHENTICATED';
    case 403:
      return 'PERMISSION_DENIED';
    case 404:
      return 'NOT_FOUND';
    case 409:
      return 'CONFLICT';
    case 413:
      return 'PAYLOAD_TOO_LARGE';
    case 429:
      return 'RATE_LIMITED';
    case 502:
    case 503:
    case 504:
      return 'UNAVAILABLE';
    default:
      return 'INTERNAL';
  }
}

/** 把 fetch 抛出的异常统一成 ApiError：用户取消 → ABORTED，超时 → TIMEOUT，其它 → NETWORK_ERROR。 */
export function toNetworkError(
  err: unknown,
  userSignal: AbortSignal | undefined,
  timedOut = false,
): ApiError {
  if (err instanceof ApiError) return err;
  if (userSignal?.aborted === true) return new ApiError(CLIENT_ERROR.ABORTED, '已取消', 0);
  if (timedOut) return new ApiError(CLIENT_ERROR.TIMEOUT, '请求超时', 0);
  return new ApiError(CLIENT_ERROR.NETWORK_ERROR, '网络连接失败', 0);
}

interface AbortGuard {
  signal: AbortSignal;
  timedOut: () => boolean;
  dispose: () => void;
}

/**
 * 合并调用方的 signal 和超时。手动实现而不是用 AbortSignal.any / AbortSignal.timeout：
 * 一是兼容旧版 Safari，二是能区分「超时」和「用户取消」，三是计时覆盖读取响应体的过程。
 */
export function createAbortGuard(
  userSignal: AbortSignal | undefined,
  timeoutMs: number,
): AbortGuard {
  const controller = new AbortController();
  let timedOut = false;
  const onAbort = (): void => controller.abort(userSignal?.reason);
  if (userSignal?.aborted === true) {
    controller.abort(userSignal.reason);
  } else {
    userSignal?.addEventListener('abort', onAbort, { once: true });
  }
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort(new DOMException('请求超时', 'TimeoutError'));
  }, timeoutMs);
  return {
    signal: controller.signal,
    timedOut: () => timedOut,
    dispose: () => {
      clearTimeout(timer);
      userSignal?.removeEventListener('abort', onAbort);
    },
  };
}

export interface UploadOptions {
  onProgress?: (loaded: number, total: number) => void;
  signal?: AbortSignal;
  idempotencyKey?: string;
  /** 默认 10 分钟；按大文件和慢网络估算 */
  timeoutMs?: number;
}

/** multipart 上传。fetch 不提供上传进度，这里用 XMLHttpRequest。 */
export function upload<T>(path: string, form: FormData, options: UploadOptions = {}): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    if (options.signal?.aborted === true) {
      reject(new ApiError(CLIENT_ERROR.ABORTED, '已取消', 0));
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open('POST', buildUrl(path));
    xhr.setRequestHeader('Accept', 'application/json');
    xhr.setRequestHeader(CSRF_HEADER, CSRF_VALUE);
    if (options.idempotencyKey !== undefined) {
      xhr.setRequestHeader('Idempotency-Key', options.idempotencyKey);
    }
    xhr.timeout = options.timeoutMs ?? DEFAULT_UPLOAD_TIMEOUT_MS;
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) options.onProgress?.(event.loaded, event.total);
    };
    const onAbort = (): void => xhr.abort();
    options.signal?.addEventListener('abort', onAbort, { once: true });
    const cleanup = (): void => options.signal?.removeEventListener('abort', onAbort);
    xhr.onload = () => {
      cleanup();
      // 把 XHR 结果包装成 Response，复用 unwrap 的解包和 401 处理
      let response: Response;
      try {
        response = new Response(xhr.responseText, {
          status: xhr.status,
          headers: {
            'Content-Type': xhr.getResponseHeader('Content-Type') ?? 'application/json',
          },
        });
      } catch {
        reject(new ApiError('INTERNAL', '响应格式错误', xhr.status));
        return;
      }
      unwrap<T>(response).then(resolve, reject);
    };
    xhr.onerror = () => {
      cleanup();
      reject(new ApiError(CLIENT_ERROR.NETWORK_ERROR, '网络连接失败', 0));
    };
    xhr.ontimeout = () => {
      cleanup();
      reject(new ApiError(CLIENT_ERROR.TIMEOUT, '请求超时', 0));
    };
    xhr.onabort = () => {
      cleanup();
      reject(new ApiError(CLIENT_ERROR.ABORTED, '已取消', 0));
    };
    xhr.send(form);
  });
}

export interface DownloadOptions {
  method?: 'GET' | 'POST';
  body?: unknown;
  signal?: AbortSignal;
  /** total 为 undefined 表示服务端没有给出 Content-Length */
  onProgress?: (loaded: number, total: number | undefined) => void;
  timeoutMs?: number;
}

export interface DownloadResult {
  blob: Blob;
  fileName: string | undefined;
}

/** 文件下载（原文件、数据导出）。成功时不套统一响应体；出错时服务端返回统一响应体。 */
export async function download(
  path: string,
  options: DownloadOptions = {},
): Promise<DownloadResult> {
  const { method = 'GET', body, signal, onProgress } = options;
  const headers: Record<string, string> = {};
  if (method !== 'GET') headers[CSRF_HEADER] = CSRF_VALUE;
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  const guard = createAbortGuard(signal, options.timeoutMs ?? DEFAULT_DOWNLOAD_TIMEOUT_MS);
  try {
    const response = await fetch(buildUrl(path), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
      signal: guard.signal,
    });
    if (!response.ok) {
      await unwrap<never>(response);
    }
    const contentType = response.headers.get('Content-Type') ?? 'application/octet-stream';
    const lengthHeader = response.headers.get('Content-Length');
    const total = lengthHeader === null ? undefined : Number(lengthHeader);
    const chunks: Uint8Array<ArrayBuffer>[] = [];
    let loaded = 0;
    if (response.body) {
      const reader = response.body.getReader();
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        chunks.push(value);
        loaded += value.byteLength;
        onProgress?.(loaded, total);
      }
    }
    return {
      blob: new Blob(chunks, { type: contentType }),
      fileName: parseContentDispositionFileName(response.headers.get('Content-Disposition')),
    };
  } catch (err) {
    throw toNetworkError(err, signal, guard.timedOut());
  } finally {
    guard.dispose();
  }
}

/** 解析 Content-Disposition 的文件名，优先 RFC 6266 的 filename*=UTF-8''… 写法。 */
export function parseContentDispositionFileName(header: string | null): string | undefined {
  if (header === null) return undefined;
  const extended = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/.exec(header);
  if (extended?.[1] !== undefined) {
    try {
      return decodeURIComponent(extended[1].trim());
    } catch {
      // 编码不合法时退回到普通 filename
    }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/.exec(header);
  return plain?.[1]?.trim();
}
