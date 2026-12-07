import type { ReactNode } from 'react';

export interface EmptyProps {
  message: string;
  action?: ReactNode;
}

/** 空状态。 */
export function Empty({ message, action }: EmptyProps) {
  return (
    <div className="flex flex-col items-center gap-3 px-6 py-10 text-center text-muted">
      <p>{message}</p>
      {action}
    </div>
  );
}
