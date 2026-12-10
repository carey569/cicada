import { useMutation } from '@tanstack/react-query';
import { useNavigate } from 'react-router';
import { ApiError } from '../../../shared/api/api-error';
import { errorCode, toUserMessage } from '../../../shared/api/errors';
import { fromDateTimeLocalValue } from '../../../shared/lib/format-date';
import { getUserTimeZone } from '../../../shared/lib/timezone';
import { showToast } from '../../../shared/lib/toast';
import { createReminder, updateReminder } from '../api';
import { sortAdvance } from '../lib/advance-options';
import { isLunarRepeat, lunarDateOf, repeatToRrule } from '../lib/rrule-options';
import { reminderPath, type Reminder, type ReminderFormValues } from '../model';
import { useInvalidateReminders } from './useInvalidateReminders';

export interface ReminderFieldErrors {
  title?: string;
  fireAt?: string;
  repeat?: string;
  form?: string;
}

/** 把表单值转成请求字段；时间按提醒时区理解，转成带时区的 RFC 3339。 */
export function toReminderRequest(
  values: ReminderFormValues,
  timeZone: string,
): {
  title: string;
  note: string | null;
  fireAt: string;
  rrule: string | null;
  advance: string[];
} {
  const fireAt = fromDateTimeLocalValue(values.fireAtLocal, timeZone);
  if (fireAt === undefined) {
    throw new ApiError('INVALID_ARGUMENT', '请选择提醒时间', 400);
  }
  const date = new Date(fireAt);
  if (isLunarRepeat(values.repeat) && lunarDateOf(date, timeZone) === undefined) {
    throw new ApiError('INVALID_ARGUMENT', '农历重复只支持 1901–2100 年', 400);
  }
  const rrule = repeatToRrule(values.repeat, date, timeZone, values.customRrule);
  return {
    title: values.title.trim(),
    note: values.note.trim() === '' ? null : values.note.trim(),
    fireAt,
    rrule: rrule ?? null,
    advance: sortAdvance(values.advance),
  };
}

/** 把接口错误放到对应字段下面。 */
export function toFieldErrors(error: unknown): ReminderFieldErrors {
  if (error === null || error === undefined) return {};
  const code = errorCode(error);
  if (code === 'REMINDER_IN_PAST') return { fireAt: toUserMessage(error) };
  if (code === 'REMINDER_INVALID_RRULE') {
    // 后端的 message 写明了原因（如「间隔不能小于 1 分钟」）
    const detail = error instanceof ApiError ? error.message : '';
    return { repeat: detail === '' ? toUserMessage(error) : `重复规则无效：${detail}` };
  }
  if (code === 'INVALID_ARGUMENT' && error instanceof ApiError && error.status === 400) {
    return { form: error.message === '' ? toUserMessage(error) : error.message };
  }
  return { form: toUserMessage(error) };
}

/**
 * 新建或编辑提醒。编辑时只提交改动的字段：只改标题不会触发改时间（改时间会清空推迟）。
 */
export function useSaveReminder(existing: Reminder | undefined, initial: ReminderFormValues) {
  const navigate = useNavigate();
  const invalidate = useInvalidateReminders();
  const mutation = useMutation({
    mutationFn: async (values: ReminderFormValues): Promise<Reminder> => {
      const timeZone = existing?.timeZone ?? getUserTimeZone();
      const next = toReminderRequest(values, timeZone);
      if (existing === undefined) {
        return createReminder({ ...next, timezone: timeZone });
      }
      const previous = toReminderRequest(initial, timeZone);
      const patch: {
        title?: string;
        note?: string | null;
        fireAt?: string;
        rrule?: string | null;
        advance?: string[];
      } = {};
      if (next.title !== previous.title) patch.title = next.title;
      if (next.note !== previous.note) patch.note = next.note;
      if (next.fireAt !== previous.fireAt || next.rrule !== previous.rrule) {
        patch.fireAt = next.fireAt;
        patch.rrule = next.rrule;
      }
      if (next.advance.join(',') !== previous.advance.join(',')) patch.advance = next.advance;
      if (Object.keys(patch).length === 0) return existing;
      return updateReminder(existing.id, patch);
    },
    onSuccess: async (reminder) => {
      await invalidate(reminder);
      showToast(existing === undefined ? '提醒已创建' : '提醒已保存');
      void navigate(reminderPath(reminder.id), { replace: true });
    },
  });
  return {
    save: (values: ReminderFormValues) => mutation.mutate(values),
    isSaving: mutation.isPending,
    errors: toFieldErrors(mutation.error),
  };
}
