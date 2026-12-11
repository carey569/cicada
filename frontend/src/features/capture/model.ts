import type { RecordKind, RecordStatus } from '../library';

/** 离线队列里的一条记录（IndexedDB 对象仓库 pendingCaptures） */
export interface PendingCapture {
  /** crypto.randomUUID() */
  localId: string;
  /** crypto.randomUUID()，重放时不变，保证同一条记录只创建一次 */
  idempotencyKey: string;
  /** file 包括语音、图片和其它文件 */
  kind: 'text' | 'file';
  /** 文字内容，或文件的附言 */
  text?: string | undefined;
  blob?: Blob | undefined;
  fileName?: string | undefined;
  mime?: string | undefined;
  /** 照片的拍摄时间（RFC 3339，压缩前从 EXIF 读出）；不是照片或读不出时为空 */
  takenAt?: string | undefined;
  /** 本机记录时间（RFC 3339） */
  capturedAt: string;
  status: 'pending' | 'uploading' | 'failed';
  attempts: number;
  /** 毫秒时间戳，退避用 */
  nextAttemptAt?: number | undefined;
  lastErrorCode?: string | undefined;
}

export type NewCapture =
  | { kind: 'text'; text: string }
  | {
      kind: 'file';
      blob: Blob;
      fileName: string;
      mime: string;
      text?: string | undefined;
      takenAt?: string | undefined;
    };

/** 选中、还没保存的附件（保存附件面板里的一项） */
export interface SelectedAttachment {
  /** 本次选择内唯一，用作列表 key 和移除时的标识 */
  id: string;
  file: File;
  /** 图片预览的 object URL；不是图片时为 undefined */
  previewUrl: string | undefined;
}

/** 批量保存的进度 */
export interface SaveProgress {
  done: number;
  total: number;
}

export interface DetectedReminder {
  id: string;
  title: string;
  nextFireAt: Date | undefined;
  cancelled: boolean;
}

/** 还没采纳的提醒建议 */
export interface SuggestedReminder {
  id: string;
  title: string;
  /** 采纳后第一次提醒的时间 */
  fireAt: Date;
  rrule: string | undefined;
}

/** 时间线上的一条服务端记录 */
export interface TimelineEntry {
  id: string;
  kind: RecordKind;
  /** 没有标题时用正文前 40 字 */
  title: string;
  status: RecordStatus;
  capturedAt: Date;
  errorCode: string | undefined;
  errorMessage: string | undefined;
  warnings: string[];
  retryable: boolean;
  reminders: DetectedReminder[];
  suggestions: SuggestedReminder[];
}

export interface TimelinePage {
  entries: TimelineEntry[];
  total: number;
  page: number;
  pageSize: number;
}

export interface TimelineDay {
  key: string;
  label: string;
  entries: TimelineEntry[];
}
