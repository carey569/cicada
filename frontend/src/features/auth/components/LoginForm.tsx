import { useState, type FormEvent } from 'react';
import { toUserMessage } from '../../../shared/api/errors';
import { Button } from '../../../shared/ui/Button';

export interface LoginFormProps {
  isPending: boolean;
  error: unknown;
  onSubmit: (password: string) => void;
}

/** 只有密码一个输入框（单用户），自动聚焦，回车提交。 */
export function LoginForm({ isPending, error, onSubmit }: LoginFormProps) {
  const [password, setPassword] = useState('');

  const handleSubmit = (event: FormEvent): void => {
    event.preventDefault();
    if (password === '' || isPending) return;
    onSubmit(password);
  };

  return (
    <form onSubmit={handleSubmit} className="flex w-full flex-col gap-4">
      <label className="flex flex-col gap-1">
        <span className="text-sm text-muted">密码</span>
        <input
          type="password"
          autoComplete="current-password"
          // 登录页只有这一个输入框，打开即输入
          autoFocus
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          aria-invalid={error !== null}
          aria-describedby={error === null ? undefined : 'login-error'}
          className="min-h-12 rounded-md border border-border bg-surface px-3"
        />
      </label>
      <Button type="submit" variant="primary" size="lg" disabled={password === '' || isPending}>
        {isPending ? '登录中…' : '登录'}
      </Button>
      {error !== null && (
        <p id="login-error" role="alert" className="text-sm text-danger">
          {toUserMessage(error)}
        </p>
      )}
    </form>
  );
}
