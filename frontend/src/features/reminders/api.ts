import { request } from '../../shared/api/client';
import type { components } from '../../shared/api/schema';
import type { Reminder, ReminderDetail, ReminderGroup, ReminderPage, SnoozeChoice } from './model';

type ReminderDto = components['schemas']['ReminderOut'];
type ReminderDetailDto = components['schemas']['ReminderDetailOut'];
type ReminderListPageDto = components['schemas']['Page_ReminderOut_'];
type CreateReminderRequest = components['schemas']['CreateReminderIn'];
type UpdateReminderRequest = components['schemas']['UpdateReminderIn'];
type CompleteReminderRequest = components['schemas']['CompleteReminderIn'];
type SnoozeReminderRequest = components['schemas']['SnoozeReminderIn'];

function optionalDate(value: string | null | undefined): Date | undefined {
  return value === null || value === undefined ? undefined : new Date(value);
}

export function toReminder(dto: ReminderDto): Reminder {
  return {
    id: dto.id,
    title: dto.title,
    note: dto.note ?? undefined,
    status: dto.status,
    timeZone: dto.timezone,
    fireAt: new Date(dto.fireAt),
    rrule: dto.rrule ?? undefined,
    recurrenceLabel: dto.recurrenceLabel ?? undefined,
    dueAt: optionalDate(dto.dueAt),
    nextFireAt: optionalDate(dto.nextFireAt),
    advance: dto.advance,
    advanceLabel: dto.advanceLabel ?? undefined,
    nextNoticeAt: optionalDate(dto.nextNoticeAt),
    snoozeUntil: optionalDate(dto.snoozeUntil),
    lastFiredAt: optionalDate(dto.lastFiredAt),
    source: dto.source,
    sourceRecordId: dto.sourceRecordId ?? undefined,
    sourceMessageId: dto.sourceMessageId ?? undefined,
    fireCount: dto.fireCount,
  };
}

function toReminderDetail(dto: ReminderDetailDto): ReminderDetail {
  return {
    ...toReminder(dto),
    fires: dto.fires.map((fire) => ({
      id: fire.id,
      occurrenceAt: new Date(fire.occurrenceAt),
      firedAt: optionalDate(fire.firedAt),
      ackAction: fire.ackAction ?? undefined,
    })),
  };
}

function reminderUrl(id: string, action?: string): string {
  const base = `/api/v1/reminders/${encodeURIComponent(id)}`;
  return action === undefined ? base : `${base}/${action}`;
}

/** GET /api/v1/reminders?group=… */
export async function fetchReminders(
  params: { group: ReminderGroup; page?: number; pageSize?: number },
  signal?: AbortSignal,
): Promise<ReminderPage> {
  const dto = await request<ReminderListPageDto>('/api/v1/reminders', {
    query: { group: params.group, page: params.page ?? 1, pageSize: params.pageSize ?? 20 },
    signal,
  });
  return { items: dto.items.map(toReminder), total: dto.total };
}

/** GET /api/v1/reminders/{reminder_id} */
export async function fetchReminder(id: string, signal?: AbortSignal): Promise<ReminderDetail> {
  return toReminderDetail(await request<ReminderDetailDto>(reminderUrl(id), { signal }));
}

/** POST /api/v1/reminders */
export async function createReminder(body: CreateReminderRequest): Promise<Reminder> {
  return toReminder(await request<ReminderDto>('/api/v1/reminders', { method: 'POST', body }));
}

/** PATCH /api/v1/reminders/{reminder_id}（只传改动的字段） */
export async function updateReminder(id: string, body: UpdateReminderRequest): Promise<Reminder> {
  return toReminder(await request<ReminderDto>(reminderUrl(id), { method: 'PATCH', body }));
}

/** POST /api/v1/reminders/{reminder_id}/complete；fireId 让通知按钮的重复点击幂等 */
export async function completeReminder(id: string, fireId?: string): Promise<Reminder> {
  const body: CompleteReminderRequest = fireId === undefined ? {} : { fireId };
  return toReminder(
    await request<ReminderDto>(reminderUrl(id, 'complete'), { method: 'POST', body }),
  );
}

/** POST /api/v1/reminders/{reminder_id}/snooze */
export async function snoozeReminder(
  id: string,
  choice: SnoozeChoice,
  fireId?: string,
): Promise<Reminder> {
  const body: SnoozeReminderRequest =
    choice.option === 'custom'
      ? { option: 'custom', until: choice.until.toISOString() }
      : { option: choice.option };
  if (fireId !== undefined) body.fireId = fireId;
  return toReminder(
    await request<ReminderDto>(reminderUrl(id, 'snooze'), { method: 'POST', body }),
  );
}

/** DELETE /api/v1/reminders/{reminder_id}：实际是取消，保留历史 */
export async function deleteReminder(id: string): Promise<void> {
  await request<null>(reminderUrl(id), { method: 'DELETE' });
}
