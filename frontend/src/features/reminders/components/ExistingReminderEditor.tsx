import { ErrorState } from '../../../shared/ui/ErrorState';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { useReminder } from '../hooks/useReminder';
import { ReminderEditor } from './ReminderEditor';

export interface ExistingReminderEditorProps {
  id: string;
}

/** 编辑已有提醒：先加载，再显示表单。 */
export function ExistingReminderEditor({ id }: ExistingReminderEditorProps) {
  const query = useReminder(id);
  if (query.isPending) return <Skeleton rows={4} />;
  if (query.error !== null) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  }
  return <ReminderEditor key={query.data.id} reminder={query.data} />;
}
