import { HttpResponse } from 'msw';

/** 成功的统一响应体 */
export function ok(data: unknown, status = 200) {
  return HttpResponse.json(
    { code: 'OK', message: '成功', data, requestId: 'req_test' },
    { status },
  );
}

/** 失败的统一响应体 */
export function fail(code: string, status: number, message = '失败', data: unknown = null) {
  return HttpResponse.json({ code, message, data, requestId: 'req_err' }, { status });
}
