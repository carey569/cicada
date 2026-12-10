import { useState, type FormEvent } from 'react';
import { fromDateTimeLocalValue } from '../../../shared/lib/format-date';
import { Button } from '../../../shared/ui/Button';
import type { ReminderFieldErrors } from '../hooks/useSaveReminder';
import { normalizeRrule } from '../lib/rrule-options';
import type { ReminderFormValues } from '../model';
import { AdvancePicker } from './AdvancePicker';
import { RepeatPicker } from './RepeatPicker';

export interface ReminderFormProps {
  initial: ReminderFormValues;
  timeZone: string;
  isSaving: boolean;
  errors: ReminderFieldErrors;
  submitLabel: string;
  /** 编辑已有提醒时，后端给的重复规则描述（如「每年除夕 20:00」） */
  recurrenceLabel?: string | undefined;
  onSubmit: (values: ReminderFormValues) => void;
}

/** 新建 / 编辑提醒的表单。 */
export function ReminderForm({
  initial,
  timeZone,
  isSaving,
  errors,
  submitLabel,
  recurrenceLabel,
  onSubmit,
}: ReminderFormProps) {
  const [values, setValues] = useState(initial);
  const [titleError, setTitleError] = useState<string | undefined>(undefined);
  const fireAtIso = fromDateTimeLocalValue(values.fireAtLocal, timeZone);
  const fireAtDate = fireAtIso === undefined ? undefined : new Date(fireAtIso);
  const titleMessage = titleError ?? errors.title;
  // 认不出的规则（如「每年除夕」）显示后端的描述，改过规则后就不再适用
  const customHint =
    recurrenceLabel !== undefined &&
    initial.repeat === 'custom' &&
    normalizeRrule(values.customRrule) === normalizeRrule(initial.customRrule)
      ? `当前规则：${recurrenceLabel}`
      : undefined;

  const handleSubmit = (event: FormEvent): void => {
    event.preventDefault();
    if (values.title.trim() === '') {
      setTitleError('请填写标题');
      return;
    }
    onSubmit(values);
  };

  return (
    <form onSubmit={handleSubmit} noValidate className="flex flex-col gap-4 px-4 py-4">
      <div className="flex flex-col gap-1">
        <label className="flex flex-col gap-1">
          <span className="text-sm text-muted">标题</span>
          <input
            value={values.title}
            onChange={(event) => {
              setValues({ ...values, title: event.target.value });
              setTitleError(undefined);
            }}
            maxLength={200}
            required
            aria-invalid={titleMessage !== undefined}
            aria-describedby={titleMessage === undefined ? undefined : 'title-error'}
            className="min-h-touch rounded-sm border border-border bg-surface px-3"
          />
        </label>
        {titleMessage !== undefined && (
          <span id="title-error" role="alert" className="text-sm text-danger">
            {titleMessage}
          </span>
        )}
      </div>
      <div className="flex flex-col gap-1">
        <label className="flex flex-col gap-1">
          <span className="text-sm text-muted">时间</span>
          <input
            type="datetime-local"
            value={values.fireAtLocal}
            onChange={(event) => setValues({ ...values, fireAtLocal: event.target.value })}
            required
            aria-invalid={errors.fireAt !== undefined}
            aria-describedby={errors.fireAt === undefined ? undefined : 'fire-at-error'}
            className="min-h-touch rounded-sm border border-border bg-surface px-3"
          />
        </label>
        {errors.fireAt !== undefined && (
          <span id="fire-at-error" role="alert" className="text-sm text-danger">
            {errors.fireAt}
          </span>
        )}
      </div>
      <RepeatPicker
        value={values.repeat}
        customRrule={values.customRrule}
        date={fireAtDate}
        timeZone={timeZone}
        customHint={customHint}
        error={errors.repeat}
        onChange={(repeat) => setValues({ ...values, repeat })}
        onCustomChange={(customRrule) => setValues({ ...values, customRrule })}
      />
      <AdvancePicker
        value={values.advance}
        onChange={(advance) => setValues({ ...values, advance })}
      />
      <label className="flex flex-col gap-1">
        <span className="text-sm text-muted">备注</span>
        <textarea
          value={values.note}
          onChange={(event) => setValues({ ...values, note: event.target.value })}
          maxLength={2000}
          rows={3}
          className="rounded-sm border border-border bg-surface px-3 py-2"
        />
      </label>
      {errors.form !== undefined && (
        <p role="alert" className="rounded-sm bg-danger-soft px-3 py-2 text-sm text-danger">
          {errors.form}
        </p>
      )}
      <Button type="submit" variant="primary" size="lg" disabled={isSaving}>
        {isSaving ? '保存中…' : submitLabel}
      </Button>
    </form>
  );
}
