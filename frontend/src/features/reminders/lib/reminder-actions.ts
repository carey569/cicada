import type { Reminder } from '../model';

const DAY_MS = 24 * 60 * 60 * 1000;

/** 单次提醒在已推送 / 已错过时可推迟；重复提醒要有最近 24 小时内的一次触发（提醒与推送 §2.3）。 */
export function canSnooze(reminder: Reminder, now = new Date()): boolean {
  if (reminder.rrule === undefined) {
    return reminder.status === 'fired' || reminder.status === 'missed';
  }
  return (
    reminder.status === 'active' &&
    reminder.lastFiredAt !== undefined &&
    now.getTime() - reminder.lastFiredAt.getTime() < DAY_MS
  );
}

/** 未完成、未取消的提醒可以完成、修改时间、取消。 */
export function isOpen(reminder: Reminder): boolean {
  return (
    reminder.status === 'active' || reminder.status === 'fired' || reminder.status === 'missed'
  );
}

/** 列表和详情里显示的时间：等待中的显示下一次，已推送的显示计划时间。 */
export function displayTime(reminder: Reminder): Date {
  return reminder.nextFireAt ?? reminder.dueAt ?? reminder.fireAt;
}
