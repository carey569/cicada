import type { ReactNode } from 'react';

export interface PageHeaderProps {
  title: ReactNode;
  left?: ReactNode;
  right?: ReactNode;
}

/** 顶栏：页面标题 + 左右操作区。顶部留出刘海区域。 */
export function PageHeader({ title, left, right }: PageHeaderProps) {
  return (
    <header className="sticky top-0 z-10 border-b border-border bg-bg/95 pt-[env(safe-area-inset-top)] backdrop-blur">
      <div className="mx-auto flex h-header max-w-content items-center gap-1 px-2">
        <div className="flex min-w-touch items-center">{left}</div>
        <h1 className="min-w-0 flex-1 truncate px-1 text-base font-semibold">{title}</h1>
        <div className="flex min-w-touch items-center justify-end gap-1">{right}</div>
      </div>
    </header>
  );
}
