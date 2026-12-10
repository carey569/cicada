import { getUserTimeZone } from '../../../shared/lib/timezone';
import { useSaveReminder } from '../hooks/useSaveReminder';
import { emptyFormValues, formValuesFromReminder } from '../lib/form-values';
import type { Reminder } from '../model';
import { ReminderForm } from './ReminderForm';

export interface ReminderEditorProps {
  /** undefined 表示新建 */
  reminder: Reminder | undefined;
}

/** 表单 + 保存逻辑。 */
export function ReminderEditor({ reminder }: ReminderEditorProps) {
  const timeZone = reminder?.timeZone ?? getUserTimeZone();
  const initial = reminder ? formValuesFromReminder(reminder) : emptyFormValues(timeZone);
  const { save, isSaving, errors } = useSaveReminder(reminder, initial);
  return (
    <ReminderForm
      initial={initial}
      timeZone={timeZone}
      isSaving={isSaving}
      errors={errors}
      submitLabel={reminder ? '保存' : '创建提醒'}
      recurrenceLabel={reminder?.recurrenceLabel}
      onSubmit={save}
    />
  );
}
