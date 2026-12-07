import { useLocation, useNavigate, useParams } from 'react-router';
import { Button } from '../../../shared/ui/Button';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Icon } from '../../../shared/ui/Icon';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { ReminderDetailView } from '../components/ReminderDetailView';
import { usePendingNotificationAction } from '../hooks/usePendingNotificationAction';
import { useReminder } from '../hooks/useReminder';

/** 提醒详情页；推送通知的 url 指向这里。 */
export function ReminderDetailPage() {
  const { reminderId = '' } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const query = useReminder(reminderId);
  usePendingNotificationAction(query.data);

  const header = (
    <PageHeader
      title="提醒"
      left={
        <Button
          variant="ghost"
          size="icon"
          aria-label="返回"
          onClick={() => {
            if (location.key === 'default') void navigate('/reminders');
            else void navigate(-1);
          }}
        >
          <Icon name="back" />
        </Button>
      }
    />
  );

  return (
    <>
      {header}
      {query.isPending ? (
        <Skeleton rows={3} />
      ) : query.error !== null ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <ReminderDetailView reminder={query.data} />
      )}
    </>
  );
}
