import { request, upload } from '../../shared/api/client';
import type { components } from '../../shared/api/schema';
import { RECORD_KIND_LABELS } from '../library';
import type { TimelineEntry, TimelinePage } from './model';

type RecordDto = components['schemas']['RecordOut'];
type RecordPageDto = components['schemas']['RecordPageOut'];
type CreateRecordRequest = components['schemas']['CreateRecordIn'];

export const TIMELINE_PAGE_SIZE = 20;
const TITLE_FALLBACK_CHARS = 40;

function titleOf(dto: RecordDto): string {
  if (dto.title !== null && dto.title.trim() !== '') return dto.title;
  const text = dto.note.trim() || dto.rawText.trim();
  if (text !== '') return Array.from(text).slice(0, TITLE_FALLBACK_CHARS).join('');
  if (dto.file?.name) return dto.file.name;
  return RECORD_KIND_LABELS[dto.kind];
}

export function toTimelineEntry(dto: RecordDto): TimelineEntry {
  return {
    id: dto.id,
    kind: dto.kind,
    title: titleOf(dto),
    status: dto.status,
    capturedAt: new Date(dto.capturedAt),
    errorCode: dto.error?.code,
    errorMessage: dto.error?.message,
    warnings: dto.warnings,
    retryable: dto.retryable,
    reminders: dto.reminders.map((ref) => {
      const next = ref.nextFireAt ?? ref.fireAt;
      return {
        id: ref.reminderId,
        title: ref.title,
        nextFireAt: new Date(next),
        cancelled: ref.status === 'cancelled',
      };
    }),
    // 已采纳的建议对应的提醒已经在 reminders 里，不再显示建议卡片
    suggestions: dto.reminderSuggestions
      .filter((s) => !s.accepted)
      .map((s) => ({
        id: s.id,
        title: s.title,
        // 按规则算出的第一次提醒时间（农历日期不用模型换算的）；算不出时退回模型给的时间
        fireAt: new Date(s.nextFireAt ?? s.fireAt),
        rrule: s.rrule ?? undefined,
      })),
  };
}

/** GET /api/v1/records（不带 q，按时间倒序）：「记」页的最近记录时间线 */
export async function fetchRecentRecords(
  page: number,
  signal?: AbortSignal,
): Promise<TimelinePage> {
  const dto = await request<RecordPageDto>('/api/v1/records', {
    query: { page, pageSize: TIMELINE_PAGE_SIZE },
    signal,
  });
  return {
    entries: dto.items.map(toTimelineEntry),
    total: dto.total,
    page: dto.page,
    pageSize: dto.pageSize,
  };
}

/**
 * POST /api/v1/records：文字或链接记录（纯链接由后端自动判为 link）。
 * 同一个 Idempotency-Key 重放时后端返回 200 和同一条记录（Idempotent-Replayed: true）。
 */
export async function createTextRecord(
  input: { text: string; capturedAt: string; idempotencyKey: string },
  signal?: AbortSignal,
): Promise<TimelineEntry> {
  const body: CreateRecordRequest = { text: input.text, capturedAt: input.capturedAt };
  const dto = await request<RecordDto>('/api/v1/records', {
    method: 'POST',
    body,
    idempotencyKey: input.idempotencyKey,
    signal,
  });
  return toTimelineEntry(dto);
}

export interface UploadRecordFileInput {
  blob: Blob;
  fileName: string;
  caption: string | undefined;
  capturedAt: string;
  /** 照片的拍摄时间（RFC 3339） */
  takenAt?: string | undefined;
  idempotencyKey: string;
  onProgress?: (loaded: number, total: number) => void;
  signal?: AbortSignal;
}

/** POST /api/v1/records/files：multipart 上传语音 / 图片 / 文件，报告上传进度 */
export async function uploadRecordFile(input: UploadRecordFileInput): Promise<TimelineEntry> {
  const form = new FormData();
  form.append('file', input.blob, input.fileName);
  if (input.caption !== undefined && input.caption.trim() !== '') {
    form.append('caption', input.caption.trim());
  }
  form.append('capturedAt', input.capturedAt);
  if (input.takenAt !== undefined) form.append('takenAt', input.takenAt);
  const dto = await upload<RecordDto>('/api/v1/records/files', form, {
    idempotencyKey: input.idempotencyKey,
    onProgress: input.onProgress,
    signal: input.signal,
  });
  return toTimelineEntry(dto);
}

/** POST /api/v1/records/{record_id}/retry：加工失败后重试 */
export async function retryRecord(id: string): Promise<TimelineEntry> {
  const dto = await request<RecordDto>(`/api/v1/records/${encodeURIComponent(id)}/retry`, {
    method: 'POST',
  });
  return toTimelineEntry(dto);
}

/** POST /api/v1/records/{record_id}/reminder-suggestions/{suggestion_id}/accept：采纳提醒建议 */
export async function acceptReminderSuggestion(
  recordId: string,
  suggestionId: string,
): Promise<TimelineEntry> {
  const dto = await request<RecordDto>(
    `/api/v1/records/${encodeURIComponent(recordId)}/reminder-suggestions/${encodeURIComponent(suggestionId)}/accept`,
    { method: 'POST' },
  );
  return toTimelineEntry(dto);
}
