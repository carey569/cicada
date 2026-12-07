import { z } from 'zod';
import { request } from '../../shared/api/client';
import type { components } from '../../shared/api/schema';
import { config } from '../../shared/config';
import { dateToRfc3339 } from '../../shared/lib/format-date';
import {
  RECORD_KIND_LABELS,
  type RecordDetail,
  type RecordFilters,
  type RecordItem,
  type RecordPage,
} from './model';

type RecordDto = components['schemas']['RecordOut'];
type SearchItemDto = components['schemas']['SearchItemOut'];
type RecordPageDto = components['schemas']['RecordPageOut'];
type SearchPageDto = components['schemas']['SearchPageOut'];
type RecordDetailDto = components['schemas']['RecordDetailOut'];
type UpdateRecordRequest = components['schemas']['UpdateRecordIn'];
type DeleteRecordDto = components['schemas']['DeleteRecordOut'];

export const PAGE_SIZE = 20;
const TITLE_FALLBACK_CHARS = 40;

/** 原文件地址：同源部署时就是后端给的相对路径；前后端不同源时补上基础地址。 */
function absoluteFileUrl(url: string): string {
  return url.startsWith('/') ? `${config.apiBaseUrl}${url}` : url;
}

function fallbackTitle(dto: RecordDto): string {
  const text = dto.note.trim() || dto.rawText.trim();
  if (text !== '') return Array.from(text).slice(0, TITLE_FALLBACK_CHARS).join('');
  if (dto.file?.name) return dto.file.name;
  if (dto.sourceUrl) return dto.sourceUrl;
  return RECORD_KIND_LABELS[dto.kind];
}

function optionalDate(value: string | null | undefined): Date | undefined {
  return value === null || value === undefined ? undefined : new Date(value);
}

export function toRecordItem(dto: RecordDto | SearchItemDto): RecordItem {
  return {
    id: dto.id,
    kind: dto.kind,
    title: dto.title === null || dto.title.trim() === '' ? fallbackTitle(dto) : dto.title,
    summary: dto.summary ?? undefined,
    note: dto.note === '' ? undefined : dto.note,
    rawText: dto.rawText,
    tags: dto.tags,
    status: dto.status,
    error: dto.error ?? undefined,
    warnings: dto.warnings,
    retryable: dto.retryable,
    sourceUrl: dto.sourceUrl ?? undefined,
    file: dto.file
      ? {
          url: absoluteFileUrl(dto.file.url),
          mime: dto.file.mime,
          name: dto.file.name ?? '文件',
          size: dto.file.size,
        }
      : undefined,
    createdReminders: dto.reminders.map((ref) => ({
      id: ref.reminderId,
      title: ref.title,
      nextFireAt: optionalDate(ref.nextFireAt ?? ref.fireAt),
      cancelled: ref.status === 'cancelled',
      auto: ref.auto,
    })),
    suggestions: dto.reminderSuggestions.map((s) => ({
      id: s.id,
      title: s.title,
      fireAt: new Date(s.fireAt),
      rrule: s.rrule ?? undefined,
      accepted: s.accepted,
    })),
    capturedAt: new Date(dto.capturedAt),
    match:
      'match' in dto ? { snippet: dto.match.snippet, highlights: dto.match.highlights } : undefined,
  };
}

/** extras 是按类型变化的自由结构，只取用得到的字段 */
const extrasSchema = z.object({
  web: z.object({ siteName: z.string().nullish() }).loose().optional(),
});

function toRecordDetail(dto: RecordDetailDto): RecordDetail {
  const extras = extrasSchema.safeParse(dto.extras);
  return {
    ...toRecordItem(dto),
    content: dto.content === '' ? undefined : dto.content,
    contentTotalChars: dto.contentTotalChars,
    contentNextOffset: dto.contentNextOffset ?? undefined,
    webSiteName: extras.success ? (extras.data.web?.siteName ?? undefined) : undefined,
  };
}

/** GET /api/v1/records：有 q 时走混合检索（带命中片段），否则按时间倒序。 */
export async function searchRecords(
  filters: RecordFilters,
  page: number,
  signal?: AbortSignal,
): Promise<RecordPage> {
  const dto = await request<RecordPageDto | SearchPageDto>('/api/v1/records', {
    query: {
      q: filters.q,
      kind: filters.kind,
      tag: filters.tag,
      since: filters.since === undefined ? undefined : dateToRfc3339(filters.since),
      until: filters.until === undefined ? undefined : dateToRfc3339(filters.until, true),
      page,
      pageSize: PAGE_SIZE,
    },
    signal,
  });
  return {
    items: dto.items.map(toRecordItem),
    total: dto.total,
    page: dto.page,
    pageSize: dto.pageSize,
    degraded: 'degraded' in dto ? dto.degraded : [],
  };
}

/** GET /api/v1/records/{record_id}；contentOffset 用于分段读取长正文。 */
export async function fetchRecord(
  id: string,
  signal?: AbortSignal,
  contentOffset = 0,
): Promise<RecordDetail> {
  const dto = await request<RecordDetailDto>(`/api/v1/records/${encodeURIComponent(id)}`, {
    query: contentOffset > 0 ? { contentOffset } : undefined,
    signal,
  });
  return toRecordDetail(dto);
}

/** POST /api/v1/records/{record_id}/reminder-suggestions/{suggestion_id}/accept：把建议设为提醒。 */
export async function acceptSuggestion(recordId: string, suggestionId: string): Promise<void> {
  await request<unknown>(
    `/api/v1/records/${encodeURIComponent(recordId)}/reminder-suggestions/${encodeURIComponent(suggestionId)}/accept`,
    { method: 'POST' },
  );
}

/** PATCH /api/v1/records/{record_id}：只能改标题和标签。 */
export async function updateRecord(
  id: string,
  patch: Pick<UpdateRecordRequest, 'title' | 'tags'>,
): Promise<RecordItem> {
  const dto = await request<RecordDto>(`/api/v1/records/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    body: patch,
  });
  return toRecordItem(dto);
}

/** DELETE /api/v1/records/{record_id}：软删除，一并取消由它识别出、还没触发的提醒。 */
export async function deleteRecord(
  id: string,
): Promise<{ remindersCancelled: number; remindersKept: number }> {
  const dto = await request<DeleteRecordDto>(`/api/v1/records/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
  return { remindersCancelled: dto.remindersCancelled, remindersKept: dto.remindersKept };
}

/** POST /api/v1/records/{record_id}/retry */
export async function retryRecord(id: string): Promise<RecordItem> {
  const dto = await request<RecordDto>(`/api/v1/records/${encodeURIComponent(id)}/retry`, {
    method: 'POST',
  });
  return toRecordItem(dto);
}
