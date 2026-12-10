export type ReminderStatus = 'active' | 'fired' | 'missed' | 'done' | 'cancelled';
export type ReminderSource = 'chat' | 'capture' | 'manual';
export type ReminderGroup = 'attention' | 'upcoming' | 'recurring' | 'history';

export interface Reminder {
  id: string;
  title: string;
  note: string | undefined;
  status: ReminderStatus;
  /** 提醒自己的时区，显示时间用它 */
  timeZone: string;
  /** 单次提醒的计划时间；重复提醒是第一次的时间（RRULE 的 DTSTART） */
  fireAt: Date;
  rrule: string | undefined;
  /** 后端生成的重复规则中文描述，如「每周一 09:30」 */
  recurrenceLabel: string | undefined;
  dueAt: Date | undefined;
  /** 下一次正式提醒（含推迟，不含提前提醒）；已完成 / 已取消时为空 */
  nextFireAt: Date | undefined;
  /** 提前提醒（ISO 8601 时长，如 P30D），从早到晚 */
  advance: string[];
  /** 后端生成的提前提醒描述，如「提前 30 天、1 周」 */
  advanceLabel: string | undefined;
  /** 下一次提前提醒的时间 */
  nextNoticeAt: Date | undefined;
  snoozeUntil: Date | undefined;
  lastFiredAt: Date | undefined;
  source: ReminderSource;
  sourceRecordId: string | undefined;
  sourceMessageId: string | undefined;
  fireCount: number;
}

export interface ReminderFire {
  id: string;
  occurrenceAt: Date;
  firedAt: Date | undefined;
  ackAction: string | undefined;
}

export interface ReminderDetail extends Reminder {
  fires: ReminderFire[];
}

export interface ReminderPage {
  items: Reminder[];
  total: number;
}

export type RepeatOption =
  | 'none'
  | 'daily'
  | 'weekdays'
  | 'weekly'
  | 'monthly'
  | 'yearly'
  | 'lunarMonthly'
  | 'lunarYearly'
  | 'custom';

export type SnoozePreset = '10m' | '1h' | 'tonight' | 'tomorrow-morning';
export type SnoozeChoice = { option: SnoozePreset } | { option: 'custom'; until: Date };

/** 新建 / 编辑表单的值；提交时在 Hook 中转换为请求 DTO */
export interface ReminderFormValues {
  title: string;
  note: string;
  /** <input type="datetime-local"> 的值，按提醒时区理解 */
  fireAtLocal: string;
  repeat: RepeatOption;
  customRrule: string;
  /** 提前提醒（ISO 8601 时长） */
  advance: string[];
}

/** 提醒卡片（对话、记录里显示的摘要） */
export interface ReminderSummary {
  reminderId: string;
  title: string;
  nextFireAt: Date | undefined;
  rrule: string | undefined;
}

/** 提醒的引用（完成、推迟、取消后用来决定让哪些查询失效） */
export interface ReminderRef {
  id: string;
  sourceRecordId?: string | undefined;
}

/** 提醒详情页的路径（推送通知的 url 也指向这里）。 */
export function reminderPath(id: string): string {
  return `/reminders/${encodeURIComponent(id)}`;
}
