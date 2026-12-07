import { useNavigate, useParams } from 'react-router';
import { Button } from '../../../shared/ui/Button';
import { Icon } from '../../../shared/ui/Icon';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { ExistingReminderEditor } from '../components/ExistingReminderEditor';
import { ReminderEditor } from '../components/ReminderEditor';

/** 新建（/reminders/new）或编辑（/reminders/:id/edit）提醒。 */
export function ReminderEditPage() {
  const { reminderId } = useParams();
  const navigate = useNavigate();
  const isNew = reminderId === undefined;

  return (
    <>
      <PageHeader
        title={isNew ? '新建提醒' : '编辑提醒'}
        left={
          <Button variant="ghost" size="icon" aria-label="返回" onClick={() => void navigate(-1)}>
            <Icon name="back" />
          </Button>
        }
      />
      {isNew ? <ReminderEditor reminder={undefined} /> : <ExistingReminderEditor id={reminderId} />}
    </>
  );
}
