import type { ReactNode } from 'react';
import { errorRequestId, toUserMessage } from '../api/errors';
import { Button } from './Button';

export interface ErrorStateProps {
  error: unknown;
  onRetry?: () => void;
  /** 覆盖默认的用户提示 */
  message?: string;
  action?: ReactNode;
}

/** 错误状态：用户提示 + 请求编号 + 重试。 */
export function ErrorState({ error, onRetry, message, action }: ErrorStateProps) {
  const text = message ?? toUserMessage(error);
  const requestId = errorRequestId(error);
  return (
    <div role="alert" className="flex flex-col items-center gap-3 px-6 py-10 text-center">
      <p className="text-fg">{text}</p>
      {requestId !== undefined && !text.includes(requestId) && (
        <p className="text-xs text-muted">请求编号：{requestId}</p>
      )}
      <div className="flex gap-2">
        {onRetry && (
          <Button variant="secondary" onClick={onRetry}>
            重试
          </Button>
        )}
        {action}
      </div>
    </div>
  );
}
