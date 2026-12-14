import { z } from 'zod';
import { request } from '../../shared/api/client';
import type { components } from '../../shared/api/schema';
import { config } from '../../shared/config';
import { dateToRfc3339 } from '../../shared/lib/format-date';
import {
  RECORD_KIND_LABELS,
  type AlbumDetail,
  type AlbumPage,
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
type AlbumPageDto = components['schemas']['AlbumPageOut'];
type AlbumDetailDto = components['schemas']['AlbumDetailOut'];
type OrganizeDto = components['schemas']['OrganizeOut'];
type RemovePhotoDto = components['schemas']['RemovePhotoOut'];
type DissolveAlbumDto = components['schemas']['DissolveAlbumOut'];
type RenameAlbumRequest = components['schemas']['RenameAlbumIn'];

export const PAGE_SIZE = 20;
const TITLE_FALLBACK_CHARS = 40;

/** 原文件地址：同源部署时就是后端给的相对路径；前后端不同源时补上基础地址。 */
function absoluteFileUrl(url: string): string {
  return url.startsWith('/') ? `${config.apiBaseUrl}${url}` : url;
}

/** 图片记录的缩略图（长边 480 像素，浏览器缓存一周）。 */
function thumbnailUrl(recordId: string): string {
  return absoluteFileUrl(`/api/v1/records/${encodeURIComponent(recordId)}/thumbnail`);
}

/** 图片记录的预览（长边 2048 像素的 JPEG），HEIC 原图在页面里显示这个。 */
function previewUrl(recordId: string): string {
  return absoluteFileUrl(`/api/v1/records/${encodeURIComponent(recordId)}/preview`);
}

const NEEDS_PREVIEW_MIMES: ReadonlySet<string> = new Set(['image/heic']);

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
          displayUrl: NEEDS_PREVIEW_MIMES.has(dto.file.mime)
            ? previewUrl(dto.id)
            : absoluteFileUrl(dto.file.url),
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
    takenAt: optionalDate(dto.takenAt),
    album: dto.album ? { id: dto.album.id, title: dto.album.title } : undefined,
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

/** GET /api/v1/albums：相册列表，按结束时间倒序。 */
export async function fetchAlbums(page: number, signal?: AbortSignal): Promise<AlbumPage> {
  const dto = await request<AlbumPageDto>('/api/v1/albums', {
    query: { page, pageSize: PAGE_SIZE },
    signal,
  });
  return {
    items: dto.items.map((item) => ({
      id: item.id,
      title: item.title,
      summary: item.summary,
      startedAt: new Date(item.startedAt),
      endedAt: new Date(item.endedAt),
      photoCount: item.photoCount,
      coverUrl: item.coverRecordId === null ? undefined : thumbnailUrl(item.coverRecordId),
    })),
    total: dto.total,
    page: dto.page,
    pageSize: dto.pageSize,
    organizing: dto.organizing,
  };
}

function toAlbumDetail(dto: AlbumDetailDto): AlbumDetail {
  return {
    id: dto.id,
    title: dto.title,
    summary: dto.summary,
    startedAt: new Date(dto.startedAt),
    endedAt: new Date(dto.endedAt),
    photos: dto.photos.map((photo) => ({
      recordId: photo.recordId,
      title: photo.title,
      shotAt: new Date(photo.shotAt),
      thumbnailUrl: thumbnailUrl(photo.recordId),
      duplicates: photo.duplicates.map((recordId) => ({
        recordId,
        thumbnailUrl: thumbnailUrl(recordId),
      })),
    })),
  };
}

function albumUrl(id: string): string {
  return `/api/v1/albums/${encodeURIComponent(id)}`;
}

/** GET /api/v1/albums/{album_id}：照片按拍摄时间正序，重复的折叠在最早那张下面。 */
export async function fetchAlbum(id: string, signal?: AbortSignal): Promise<AlbumDetail> {
  return toAlbumDetail(await request<AlbumDetailDto>(albumUrl(id), { signal }));
}

/** PATCH /api/v1/albums/{album_id}：改名（之后自动整理不再改标题）。 */
export async function renameAlbum(id: string, title: string): Promise<AlbumDetail> {
  const body: RenameAlbumRequest = { title };
  return toAlbumDetail(await request<AlbumDetailDto>(albumUrl(id), { method: 'PATCH', body }));
}

/** DELETE /api/v1/albums/{album_id}：解散，照片留在库里。 */
export async function dissolveAlbum(id: string): Promise<{ photos: number }> {
  const dto = await request<DissolveAlbumDto>(albumUrl(id), { method: 'DELETE' });
  return { photos: dto.photos };
}

/** DELETE /api/v1/albums/{album_id}/photos/{record_id}：移出一张照片（连同它下面的重复照片）。 */
export async function removeAlbumPhoto(
  albumId: string,
  recordId: string,
): Promise<{ removed: string[]; albumDeleted: boolean }> {
  const dto = await request<RemovePhotoDto>(
    `${albumUrl(albumId)}/photos/${encodeURIComponent(recordId)}`,
    { method: 'DELETE' },
  );
  return { removed: dto.removed, albumDeleted: dto.albumDeleted };
}

/** POST /api/v1/albums/organize：现在整理；已有整理任务在进行时 queued 为 false。 */
export async function organizeAlbums(): Promise<{ queued: boolean }> {
  const dto = await request<OrganizeDto>('/api/v1/albums/organize', { method: 'POST' });
  return { queued: dto.queued };
}
