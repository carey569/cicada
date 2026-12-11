import type { components } from '../shared/api/schema';

type RecordDto = components['schemas']['RecordOut'];

/** 完整的记录视图（与后端 RecordOut 一致），测试里按需覆盖字段。 */
export function recordDto(overrides: Partial<RecordDto> & Pick<RecordDto, 'id'>): RecordDto {
  return {
    kind: 'text',
    origin: 'capture',
    rawText: '',
    note: '',
    sourceUrl: null,
    file: null,
    title: null,
    summary: null,
    tags: [],
    status: 'pending',
    warnings: [],
    error: null,
    retryable: false,
    reminders: [],
    reminderSuggestions: [],
    capturedAt: new Date().toISOString(),
    createdAt: new Date().toISOString(),
    processedAt: null,
    takenAt: null,
    album: null,
    ...overrides,
  };
}

/** 记录列表的一页 */
export function recordPage(items: RecordDto[]) {
  return { items, total: items.length, page: 1, pageSize: 20 };
}
