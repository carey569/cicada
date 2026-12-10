import { toDateTimeLocalValue } from '../../../shared/lib/format-date';
import type { Reminder, ReminderFormValues } from '../model';
import { normalizeRrule, rruleToRepeat } from './rrule-options';

const HOUR_MS = 60 * 60 * 1000;

/** 新建提醒的默认值：下一个整点。 */
export function emptyFormValues(timeZone: string, now = new Date()): ReminderFormValues {
  const nextHour = new Date(Math.floor(now.getTime() / HOUR_MS) * HOUR_MS + HOUR_MS);
  return {
    title: '',
    note: '',
    fireAtLocal: toDateTimeLocalValue(nextHour, timeZone),
    repeat: 'none',
    customRrule: '',
    advance: [],
  };
}

/** 编辑已有提醒时的初始值；时间取当前这一次的计划时间。 */
export function formValuesFromReminder(reminder: Reminder): ReminderFormValues {
  const anchor = reminder.dueAt ?? reminder.fireAt;
  const repeat = rruleToRepeat(reminder.rrule, anchor, reminder.timeZone);
  return {
    title: reminder.title,
    note: reminder.note ?? '',
    fireAtLocal: toDateTimeLocalValue(anchor, reminder.timeZone),
    repeat,
    customRrule:
      repeat === 'custom' && reminder.rrule !== undefined ? normalizeRrule(reminder.rrule) : '',
    advance: reminder.advance,
  };
}
