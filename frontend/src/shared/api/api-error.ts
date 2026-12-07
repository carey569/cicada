/**
 * 接口错误。服务端错误码来自统一响应体的 code；
 * 客户端错误码（NETWORK_ERROR、TIMEOUT、ABORTED、STREAM_INTERRUPTED）只在前端产生。
 */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly requestId: string | undefined;
  /** 错误响应里的 data（例如 CONFLICT 时带回已有的 turnId）。 */
  readonly data: unknown;

  constructor(code: string, message: string, status: number, requestId?: string, data?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.requestId = requestId;
    this.data = data;
  }
}

/** 客户端错误码 */
export const CLIENT_ERROR = {
  NETWORK_ERROR: 'NETWORK_ERROR',
  TIMEOUT: 'TIMEOUT',
  ABORTED: 'ABORTED',
  STREAM_INTERRUPTED: 'STREAM_INTERRUPTED',
} as const;

export function isApiError(err: unknown): err is ApiError {
  return err instanceof ApiError;
}

/** 取错误码；不是 ApiError 时返回 undefined。 */
export function errorCode(err: unknown): string | undefined {
  return isApiError(err) ? err.code : undefined;
}

/** 用户主动取消的请求，界面上不提示错误。 */
export function isAbortError(err: unknown): boolean {
  return errorCode(err) === CLIENT_ERROR.ABORTED;
}
