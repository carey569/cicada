import type { ReactNode } from 'react';

export interface ReminderSectionProps {
  title: string;
  children: ReactNode;
}

/** 提醒页的一个分组。 */
export function ReminderSection({ title, children }: ReminderSectionProps) {
  return (
    <section aria-label={title}>
      <h2 className="bg-bg px-4 pt-4 pb-1 text-sm font-semibold text-muted">{title}</h2>
      <ul>{children}</ul>
    </section>
  );
}
