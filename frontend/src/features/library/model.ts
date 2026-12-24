import type { IconName } from '../../shared/ui/Icon';

export type RecordKind = 'text' | 'link' | 'audio' | 'image' | 'file' | 'insight';
export type RecordStatus = 'pending' | 'processing' | 'ready' | 'failed';

export const RECORD_KINDS: readonly RecordKind[] = [
  'text',
  'audio',
  'link',
  'image',
  'file',
  'insight',
];

export const RECORD_KIND_LABELS: Readonly<Record<RecordKind, string>> = {
  text: '文字',
  audio: '语音',
  link: '链接',
  image: '图片',
  file: '文件',
  insight: '回顾',
};

export const RECORD_KIND_ICONS: Readonly<Record<RecordKind, IconName>> = {
  text: 'text',
  audio: 'audio',
  link: 'link',
  image: 'image',
  file: 'file',
  insight: 'text',
};

export const RECORD_STATUS_LABELS: Readonly<Record<RecordStatus, string>> = {
  pending: '等待处理',
  processing: '处理中',
  ready: '已处理',
  failed: '处理失败',
};

/** 记录的警告（记录与检索 §2.4），前端按代码显示提示 */
export const WARNING_MESSAGES: Readonly<Record<string, string>> = {
  link_fetch_failed: '网页没抓取到，只保存了链接和附言',
  link_fetch_blocked: '这个链接指向内网等受限地址，出于安全没有抓取',
  silent_audio: '录音里没有识别到说话声',
  pdf_encrypted: 'PDF 已加密，没能提取文字',
  pdf_ocr_truncated: '扫描件超过 20 页，只识别了前 20 页',
  content_truncated: '正文太长，只保留了前 100 万字',
  extraction_unsupported: '不认识的文件格式，只保存了文件',
  enrich_failed: '标题和标签没生成，用了默认标题',
  embedding_failed: '暂时只能按关键词搜到这条记录',
};

export interface RecordFileInfo {
  /** 原文件 */
  url: string;
  /** 页面里显示用的地址：HEIC 原图（电脑上的浏览器显示不了）用服务器转好的 JPEG 预览，其它就是原文件 */
  displayUrl: string;
  mime: string;
  name: string;
  size: number;
}

/** 由这条记录创建的提醒（自动识别的，或采纳建议创建的） */
export interface CreatedReminderRef {
  id: string;
  title: string;
  nextFireAt: Date | undefined;
  cancelled: boolean;
  /** 加工时自动创建的（不是采纳建议创建的） */
  auto: boolean;
}

/** 提醒建议：用户点「设为提醒」才创建 */
export interface ReminderSuggestion {
  id: string;
  title: string;
  fireAt: Date;
  rrule: string | undefined;
  accepted: boolean;
}

export interface SearchMatch {
  snippet: string;
  /** snippet 内的 [起, 止) 区间，按字符（码点）计 */
  highlights: Array<[number, number]>;
}

/** 前端的记录模型（命名为 RecordItem，避免与 TypeScript 内置的 Record 工具类型同名）。 */
export interface RecordItem {
  id: string;
  kind: RecordKind;
  /** 后端没有标题时由 api.ts 取正文前 40 字 */
  title: string;
  summary: string | undefined;
  note: string | undefined;
  rawText: string | undefined;
  tags: string[];
  status: RecordStatus;
  error: { code: string; message: string } | undefined;
  warnings: string[];
  /** 后端判断的「现在可以重试」：失败，或带可重试警告的已处理记录 */
  retryable: boolean;
  sourceUrl: string | undefined;
  file: RecordFileInfo | undefined;
  createdReminders: CreatedReminderRef[];
  suggestions: ReminderSuggestion[];
  capturedAt: Date;
  /** 照片的拍摄时间（EXIF） */
  takenAt: Date | undefined;
  /** 所在相册 */
  album: AlbumLink | undefined;
  match: SearchMatch | undefined;
}

export interface AlbumLink {
  id: string;
  title: string;
}

export interface RecordDetail extends RecordItem {
  content: string | undefined;
  contentTotalChars: number;
  contentNextOffset: number | undefined;
  webSiteName: string | undefined;
}

/** 库的筛选条件，全部放在 URL 查询参数里；日期是用户时区的 yyyy-MM-dd */
export interface RecordFilters {
  q?: string;
  kind?: RecordKind;
  tag?: string;
  since?: string;
  until?: string;
}

export interface RecordPage {
  items: RecordItem[];
  total: number;
  page: number;
  pageSize: number;
  /** 搜索时降级的检索路（例如向量检索暂不可用） */
  degraded: string[];
}

export function isRecordKind(value: string | null | undefined): value is RecordKind {
  return (
    value === 'text' ||
    value === 'audio' ||
    value === 'link' ||
    value === 'image' ||
    value === 'file'
  );
}

export function isProcessing(status: RecordStatus): boolean {
  return status === 'pending' || status === 'processing';
}

/** 失败的记录，或带可重试警告的已处理记录，可以重试（以后端的 retryable 为准）。 */
export function canRetry(record: Pick<RecordItem, 'retryable'>): boolean {
  return record.retryable;
}

/** 记录详情页的路径（回答里的引用 [#id] 链接到这里）。 */
export function recordPath(id: string): string {
  return `/library/${encodeURIComponent(id)}`;
}

/** 相册列表的一项 */
export interface AlbumSummary {
  id: string;
  title: string;
  summary: string;
  startedAt: Date;
  endedAt: Date;
  /** 不含折叠的重复照片 */
  photoCount: number;
  /** 封面缩略图地址 */
  coverUrl: string | undefined;
}

export interface AlbumPage {
  items: AlbumSummary[];
  total: number;
  page: number;
  pageSize: number;
  /** 整理任务在排队或执行 */
  organizing: boolean;
}

export interface AlbumPhotoRef {
  recordId: string;
  thumbnailUrl: string;
}

/** 相册里显示的一张照片，和折叠在它下面的重复照片 */
export interface AlbumPhoto extends AlbumPhotoRef {
  title: string;
  shotAt: Date;
  duplicates: AlbumPhotoRef[];
}

export interface AlbumDetail {
  id: string;
  title: string;
  summary: string;
  startedAt: Date;
  endedAt: Date;
  photos: AlbumPhoto[];
}

export const ALBUM_TITLE_MAX_CHARS = 30;

export function albumPath(id: string): string {
  return `/library/albums/${encodeURIComponent(id)}`;
}
