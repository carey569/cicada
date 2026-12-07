import { useState } from 'react';
import { Link } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Icon } from '../../../shared/ui/Icon';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { PushPromptBanner } from '../../settings';
import { ReminderRow } from '../components/ReminderRow';
import { ReminderSection } from '../components/ReminderSection';
import { SnoozeSheet } from '../components/SnoozeSheet';
import { useCompleteReminder, useSnoozeReminder } from '../hooks/useReminderActions';
import { useReminderList } from '../hooks/useReminderList';
import type { Reminder, SnoozeChoice } from '../model';

/** 提醒：待处理 → 已错过 → 即将到来 → 重复 → 已完成（默认折叠）。 */
export function ReminderListPage() {
  const list = useReminderList();
  const complete = useCompleteReminder();
  const snooze = useSnoozeReminder();
  const [snoozing, setSnoozing] = useState<Reminder | undefined>(undefined);
  const [historyOpen, setHistoryOpen] = useState(false);
  const onError = (err: unknown): void => showToast(toUserMessage(err), 'error');
  const busy = complete.isPending || snooze.isPending;

  const handleComplete = (reminder: Reminder): void => {
    complete.mutate(
      { reminder: { id: reminder.id, sourceRecordId: reminder.sourceRecordId } },
      { onSuccess: () => showToast(`已完成：${reminder.title}`), onError },
    );
  };

  const handleSnooze = (choice: SnoozeChoice): void => {
    if (!snoozing) return;
    snooze.mutate(
      { reminder: { id: snoozing.id, sourceRecordId: snoozing.sourceRecordId }, choice },
      {
        onSuccess: () => {
          setSnoozing(undefined);
          showToast('已推迟');
        },
        onError,
      },
    );
  };

  const header = (
    <PageHeader
      title="提醒"
      right={
        <Link
          to="/reminders/new"
          className="flex min-h-touch items-center gap-1 rounded-md px-2 text-primary"
        >
          <Icon name="plus" className="size-5" />
          新建
        </Link>
      }
    />
  );

  let body;
  const sections = list.sections;
  if (list.error !== null) {
    body = <ErrorState error={list.error} onRetry={list.refetch} />;
  } else if (list.isPending || sections === undefined) {
    body = <Skeleton rows={5} />;
  } else if (
    sections.fired.length +
      sections.missed.length +
      sections.upcoming.length +
      sections.recurring.length +
      sections.historyTotal ===
    0
  ) {
    body = <Empty message="没有提醒。在『记』或『问』里说一句『明天 9 点提醒我……』就能创建。" />;
  } else {
    const actionRow = (reminder: Reminder) => (
      <ReminderRow
        key={reminder.id}
        reminder={reminder}
        showActions
        isBusy={busy}
        onComplete={handleComplete}
        onSnooze={setSnoozing}
      />
    );
    body = (
      <>
        {sections.fired.length > 0 && (
          <ReminderSection title="待处理">{sections.fired.map(actionRow)}</ReminderSection>
        )}
        {sections.missed.length > 0 && (
          <ReminderSection title="已错过">{sections.missed.map(actionRow)}</ReminderSection>
        )}
        {sections.upcoming.length > 0 && (
          <ReminderSection title="即将到来">
            {sections.upcoming.map((reminder) => (
              <ReminderRow key={reminder.id} reminder={reminder} />
            ))}
          </ReminderSection>
        )}
        {sections.recurring.length > 0 && (
          <ReminderSection title="重复">
            {sections.recurring.map((reminder) => (
              <ReminderRow key={reminder.id} reminder={reminder} />
            ))}
          </ReminderSection>
        )}
        {sections.historyTotal > 0 && (
          <section aria-label="已完成">
            <button
              type="button"
              aria-expanded={historyOpen}
              onClick={() => setHistoryOpen((value) => !value)}
              className="flex min-h-touch w-full items-center gap-1 px-4 text-sm font-semibold text-muted"
            >
              <span aria-hidden="true">{historyOpen ? '▾' : '▸'}</span>
              已完成（{sections.historyTotal}）
            </button>
            {historyOpen && (
              <ul>
                {sections.history.map((reminder) => (
                  <ReminderRow key={reminder.id} reminder={reminder} />
                ))}
              </ul>
            )}
          </section>
        )}
      </>
    );
  }

  return (
    <>
      {header}
      <PushPromptBanner />
      {body}
      <SnoozeSheet
        open={snoozing !== undefined}
        timeZone={snoozing?.timeZone ?? 'UTC'}
        isBusy={snooze.isPending}
        onSelect={handleSnooze}
        onClose={() => setSnoozing(undefined)}
      />
    </>
  );
}
