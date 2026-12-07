import { delay, http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { fail, ok } from '../../test/envelope';
import { server } from '../../test/server';
import {
  ApiError,
  buildUrl,
  parseContentDispositionFileName,
  request,
  setUnauthorizedHandler,
  upload,
} from './client';
import { toUserMessage } from './errors';

async function captureError(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (err) {
    if (err instanceof ApiError) return err;
    throw err;
  }
  throw new Error('应该抛出 ApiError');
}

afterEach(() => setUnauthorizedHandler(undefined));

describe('request', () => {
  it('解开统一响应体，返回 data', async () => {
    server.use(http.get('*/api/v1/things/1', () => ok({ id: '1', name: '跑步' })));
    await expect(request('/api/v1/things/1')).resolves.toEqual({ id: '1', name: '跑步' });
  });

  it('code 不是 OK 时抛 ApiError，带上 code、状态和 requestId', async () => {
    server.use(http.get('*/api/v1/things/1', () => fail('RECORD_NOT_FOUND', 404, '不存在')));
    const error = await captureError(request('/api/v1/things/1'));
    expect(error).toMatchObject({ code: 'RECORD_NOT_FOUND', status: 404, requestId: 'req_err' });
    expect(toUserMessage(error)).toBe('这条记录不存在或已删除');
  });

  it('未登记的错误码提示里带请求编号', async () => {
    server.use(http.get('*/api/v1/x', () => fail('SOMETHING_NEW', 500)));
    const error = await captureError(request('/api/v1/x'));
    expect(toUserMessage(error)).toBe('系统繁忙，请稍后重试（请求编号：req_err）');
  });

  it('不是统一响应体的错误（反向代理的 502 页面）按 HTTP 状态构造错误码', async () => {
    server.use(
      http.get('*/api/v1/x', () => new HttpResponse('<html>Bad Gateway</html>', { status: 502 })),
    );
    const error = await captureError(request('/api/v1/x'));
    expect(error.code).toBe('UNAVAILABLE');
  });

  it('401 时调用注册的处理函数', async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    server.use(http.get('*/api/v1/auth/me', () => fail('UNAUTHENTICATED', 401)));
    const error = await captureError(request('/api/v1/auth/me'));
    expect(error.status).toBe(401);
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it('登录接口的「密码不正确」（也是 401）不触发跳转', async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    server.use(http.post('*/api/v1/auth/login', () => fail('LOGIN_FAILED', 401)));
    await captureError(request('/api/v1/auth/login', { method: 'POST', body: { password: 'x' } }));
    expect(handler).not.toHaveBeenCalled();
  });

  it('写请求带 CSRF 头和 JSON 请求体，GET 不带 CSRF 头', async () => {
    const seen: Array<{ method: string; csrf: string | null; body: string }> = [];
    server.use(
      http.all('*/api/v1/things', async ({ request: req }) => {
        seen.push({
          method: req.method,
          csrf: req.headers.get('X-Cicada-Csrf'),
          body: await req.text(),
        });
        return ok(null);
      }),
    );
    await request('/api/v1/things');
    await request('/api/v1/things', { method: 'POST', body: { title: 'a' }, idempotencyKey: 'k1' });
    expect(seen).toEqual([
      { method: 'GET', csrf: null, body: '' },
      { method: 'POST', csrf: '1', body: '{"title":"a"}' },
    ]);
  });

  it('创建类请求带 Idempotency-Key', async () => {
    let key: string | null = null;
    server.use(
      http.post('*/api/v1/records', ({ request: req }) => {
        key = req.headers.get('Idempotency-Key');
        return ok({});
      }),
    );
    await request('/api/v1/records', { method: 'POST', body: {}, idempotencyKey: 'abc' });
    expect(key).toBe('abc');
  });

  it('超时得到 TIMEOUT', async () => {
    server.use(
      http.get('*/api/v1/slow', async () => {
        await delay(500);
        return ok(null);
      }),
    );
    const error = await captureError(request('/api/v1/slow', { timeoutMs: 20 }));
    expect(error.code).toBe('TIMEOUT');
  });

  it('调用方取消得到 ABORTED', async () => {
    server.use(
      http.get('*/api/v1/slow', async () => {
        await delay(500);
        return ok(null);
      }),
    );
    const controller = new AbortController();
    const pending = request('/api/v1/slow', { signal: controller.signal });
    controller.abort();
    const error = await captureError(pending);
    expect(error.code).toBe('ABORTED');
  });

  it('网络不通得到 NETWORK_ERROR', async () => {
    server.use(http.get('*/api/v1/down', () => HttpResponse.error()));
    const error = await captureError(request('/api/v1/down'));
    expect(error.code).toBe('NETWORK_ERROR');
  });
});

describe('upload', () => {
  it('multipart 上传带 CSRF 头和幂等键，解开统一响应体', async () => {
    let csrf: string | null = null;
    let key: string | null = null;
    let fileName: string | undefined;
    server.use(
      http.post('*/api/v1/records/files', async ({ request: req }) => {
        csrf = req.headers.get('X-Cicada-Csrf');
        key = req.headers.get('Idempotency-Key');
        const form = await req.formData();
        const file = form.get('file');
        // MSW 解析出的是 Node 的 File，不是 jsdom 的 File，不能用 instanceof
        fileName = typeof file === 'string' ? undefined : file?.name;
        return ok({ id: '5' }, 201);
      }),
    );
    const form = new FormData();
    form.append('file', new Blob(['abc'], { type: 'text/plain' }), 'a.txt');
    await expect(
      upload('/api/v1/records/files', form, { idempotencyKey: 'k-up' }),
    ).resolves.toEqual({ id: '5' });
    expect(csrf).toBe('1');
    expect(key).toBe('k-up');
    expect(fileName).toBe('a.txt');
  });

  it('上传失败时抛出服务端错误码', async () => {
    server.use(http.post('*/api/v1/records/files', () => fail('FILE_TOO_LARGE', 413)));
    const error = await captureError(upload('/api/v1/records/files', new FormData()));
    expect(error.code).toBe('FILE_TOO_LARGE');
  });
});

describe('工具函数', () => {
  it('buildUrl 展开数组参数并跳过空值', () => {
    const url = new URL(
      buildUrl('/api/v1/records', { kind: ['text', 'audio'], q: '', tag: undefined, page: 2 }),
    );
    expect(url.pathname).toBe('/api/v1/records');
    expect(url.searchParams.getAll('kind')).toEqual(['text', 'audio']);
    expect(url.searchParams.has('q')).toBe(false);
    expect(url.searchParams.get('page')).toBe('2');
  });

  it('解析 Content-Disposition 的文件名，优先 filename*', () => {
    expect(
      parseContentDispositionFileName(
        `attachment; filename="export.zip"; filename*=UTF-8''%E5%AF%BC%E5%87%BA.zip`,
      ),
    ).toBe('导出.zip');
    expect(parseContentDispositionFileName('attachment; filename="a.pdf"')).toBe('a.pdf');
    expect(parseContentDispositionFileName(null)).toBeUndefined();
  });
});
