import { request } from '../../shared/api/client';
import type { components } from '../../shared/api/schema';
import type {
  EvolutionImportance,
  EvolutionItem,
  EvolutionStatus,
  GuidelineItem,
  GuidelineScope,
  GuidelineStatus,
  MemoryItem,
  MemoryKind,
  MemoryStatus,
  PagedResult,
  ProfileSectionKey,
  ProfileVersionSummary,
  ProfileView,
  ReflectionItem,
  ReflectionSettings,
} from './model';

type MemoryDto = components['schemas']['MemoryOut'];
type MemoryPageDto = components['schemas']['Page_MemoryOut_'];
type ProfileDto = components['schemas']['ProfileOut'];
type ProfileVersionPageDto = components['schemas']['Page_ProfileVersionSummaryOut_'];
type GuidelineDto = components['schemas']['GuidelineOut'];
type EvolutionDto = components['schemas']['EvolutionOut'];
type EvolutionPageDto = components['schemas']['Page_EvolutionOut_'];
type ReflectionDto = components['schemas']['ReflectionOut'];
type ReflectionPageDto = components['schemas']['Page_ReflectionOut_'];
type ReflectionSettingsDto = components['schemas']['ReflectionSettingsOut'];

function toMemoryKind(raw: string): MemoryKind {
  switch (raw) {
    case 'preference':
    case 'goal':
    case 'person':
    case 'habit_pattern':
    case 'value':
      return raw;
    default:
      return 'fact';
  }
}

function toMemoryStatus(raw: string): MemoryStatus {
  switch (raw) {
    case 'dormant':
    case 'superseded':
    case 'retracted':
      return raw;
    default:
      return 'active';
  }
}

function toSectionKey(raw: string): ProfileSectionKey {
  switch (raw) {
    case 'work':
    case 'relations':
    case 'health':
    case 'interests':
    case 'goals':
    case 'preferences':
    case 'values':
      return raw;
    default:
      return 'basic';
  }
}

function toGuidelineScope(raw: string): GuidelineScope {
  switch (raw) {
    case 'global':
    case 'capture':
    case 'reminder':
    case 'reflection':
    case 'decision':
      return raw;
    default:
      return 'chat';
  }
}

function toGuidelineStatus(raw: string): GuidelineStatus {
  switch (raw) {
    case 'proposed':
    case 'retired':
    case 'rejected':
      return raw;
    default:
      return 'active';
  }
}

function toEvolutionStatus(raw: string): EvolutionStatus {
  switch (raw) {
    case 'proposed':
    case 'rejected':
    case 'rolled_back':
      return raw;
    default:
      return 'applied';
  }
}

function mapMemory(dto: MemoryDto): MemoryItem {
  return {
    id: dto.id,
    kind: toMemoryKind(dto.kind),
    section: toSectionKey(dto.section),
    subject: dto.subject ?? undefined,
    content: dto.content,
    confidence: dto.confidence,
    importance: dto.importance,
    status: toMemoryStatus(dto.status),
    pinned: dto.pinned,
    sourceRefs: dto.sourceRefs,
    accessCount: dto.accessCount,
    createdBy: dto.createdBy,
    updatedAt: dto.updatedAt ? new Date(dto.updatedAt) : undefined,
  };
}

function mapProfile(dto: ProfileDto): ProfileView {
  return {
    id: dto.id ?? undefined,
    version: dto.version,
    createdAt: new Date(dto.createdAt),
    createdBy: dto.createdBy,
    reason: dto.reason,
    diffMd: dto.diffMd ?? undefined,
    sections: dto.sections.map((s) => ({
      key: toSectionKey(s.key),
      title: s.title,
      body: s.body,
      locked: s.locked,
      items: s.items,
    })),
  };
}

function mapGuideline(dto: GuidelineDto): GuidelineItem {
  return {
    id: dto.id,
    scope: toGuidelineScope(dto.scope),
    content: dto.content,
    source: dto.source,
    status: toGuidelineStatus(dto.status),
    createdAt: dto.createdAt ? new Date(dto.createdAt) : undefined,
    activatedAt: dto.activatedAt ? new Date(dto.activatedAt) : undefined,
  };
}

function mapEvolution(dto: EvolutionDto): EvolutionItem {
  return {
    id: dto.id,
    mechanism: dto.mechanism,
    action: dto.action,
    targetType: dto.targetType,
    targetId: dto.targetId,
    status: toEvolutionStatus(dto.status),
    importance: dto.importance === 'major' ? 'major' : 'minor',
    summary: dto.summary,
    reason: dto.reason,
    createdAt: dto.createdAt ? new Date(dto.createdAt) : undefined,
    rollbackable: dto.rollbackable,
  };
}

function mapReflection(dto: ReflectionDto): ReflectionItem {
  return {
    id: dto.id,
    period: dto.period,
    periodStart: dto.periodStart,
    periodEnd: dto.periodEnd,
    contentMd: dto.contentMd,
    recordId: dto.recordId ?? undefined,
    notified: dto.notified,
    createdAt: new Date(dto.createdAt),
  };
}

// -- 记忆 --------------------------------------------------------------------

export async function fetchMemories(
  params: { q?: string; kind?: MemoryKind; section?: ProfileSectionKey; page?: number },
  signal?: AbortSignal,
): Promise<PagedResult<MemoryItem>> {
  const dto = await request<MemoryPageDto>('/api/v1/memories', {
    query: {
      q: params.q || undefined,
      kind: params.kind,
      section: params.section,
      page: params.page ?? 1,
      pageSize: 30,
    },
    signal,
  });
  return {
    items: dto.items.map(mapMemory),
    total: dto.total,
    page: dto.page,
    pageSize: dto.pageSize,
  };
}

export async function createMemory(body: {
  content: string;
  kind: MemoryKind;
  section?: ProfileSectionKey;
  pinned?: boolean;
}): Promise<MemoryItem> {
  const dto = await request<MemoryDto>('/api/v1/memories', { method: 'POST', body });
  return mapMemory(dto);
}

export async function updateMemory(
  id: string,
  body: { content?: string; pinned?: boolean; kind?: MemoryKind; section?: ProfileSectionKey },
): Promise<MemoryItem> {
  const dto = await request<MemoryDto>(`/api/v1/memories/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    body,
  });
  return mapMemory(dto);
}

export async function confirmMemory(id: string): Promise<MemoryItem> {
  const dto = await request<MemoryDto>(`/api/v1/memories/${encodeURIComponent(id)}/confirm`, {
    method: 'POST',
  });
  return mapMemory(dto);
}

export async function deleteMemory(id: string): Promise<void> {
  await request<null>(`/api/v1/memories/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

// -- 画像 --------------------------------------------------------------------

export async function fetchProfile(signal?: AbortSignal): Promise<ProfileView> {
  return mapProfile(await request<ProfileDto>('/api/v1/profile', { signal }));
}

export async function fetchProfileVersions(
  signal?: AbortSignal,
): Promise<PagedResult<ProfileVersionSummary>> {
  const dto = await request<ProfileVersionPageDto>('/api/v1/profile/versions', {
    query: { page: 1, pageSize: 20 },
    signal,
  });
  return {
    items: dto.items.map((v) => ({
      id: v.id,
      version: v.version,
      createdAt: new Date(v.createdAt),
      createdBy: v.createdBy,
      reason: v.reason,
      diffMd: v.diffMd ?? undefined,
    })),
    total: dto.total,
    page: dto.page,
    pageSize: dto.pageSize,
  };
}

export async function editProfileSection(
  sectionKey: ProfileSectionKey,
  body: { body: string; baseVersion: number },
): Promise<void> {
  await request<unknown>(`/api/v1/profile/sections/${encodeURIComponent(sectionKey)}`, {
    method: 'PUT',
    body,
  });
}

export async function unlockProfileSection(sectionKey: ProfileSectionKey): Promise<void> {
  await request<unknown>(`/api/v1/profile/sections/${encodeURIComponent(sectionKey)}/unlock`, {
    method: 'POST',
  });
}

export async function rebuildProfileNow(): Promise<ProfileView> {
  return mapProfile(await request<ProfileDto>('/api/v1/profile/rebuild', { method: 'POST' }));
}

// -- 反馈 --------------------------------------------------------------------

export async function submitFeedback(body: {
  targetType: 'message' | 'reflection';
  targetId: string;
  value: -1 | 1;
  comment?: string;
}): Promise<string> {
  const dto = await request<{ feedbackId: string }>('/api/v1/feedback', {
    method: 'POST',
    body: { ...body, kind: 'thumb' },
  });
  return dto.feedbackId;
}

// -- 准则 --------------------------------------------------------------------

export async function fetchGuidelines(
  status?: GuidelineStatus,
  signal?: AbortSignal,
): Promise<GuidelineItem[]> {
  const dto = await request<GuidelineDto[]>('/api/v1/guidelines', {
    query: { status },
    signal,
  });
  return dto.map(mapGuideline);
}

export async function createGuideline(body: {
  scope: GuidelineScope;
  content: string;
}): Promise<GuidelineItem | undefined> {
  const dto = await request<GuidelineDto | null>('/api/v1/guidelines', {
    method: 'POST',
    body,
  });
  return dto ? mapGuideline(dto) : undefined;
}

export async function updateGuideline(
  id: string,
  body: { content?: string; scope?: GuidelineScope; status?: GuidelineStatus },
): Promise<GuidelineItem> {
  const dto = await request<GuidelineDto>(`/api/v1/guidelines/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    body,
  });
  return mapGuideline(dto);
}

// -- 进化日志 ----------------------------------------------------------------

export async function fetchEvolutions(
  params: { importance?: EvolutionImportance; status?: EvolutionStatus; page?: number },
  signal?: AbortSignal,
): Promise<PagedResult<EvolutionItem>> {
  const dto = await request<EvolutionPageDto>('/api/v1/evolutions', {
    query: {
      importance: params.importance,
      status: params.status,
      page: params.page ?? 1,
      pageSize: 30,
    },
    signal,
  });
  return {
    items: dto.items.map(mapEvolution),
    total: dto.total,
    page: dto.page,
    pageSize: dto.pageSize,
  };
}

export async function rollbackEvolution(id: string): Promise<string> {
  const dto = await request<{ rollbackEvolutionId: string }>(
    `/api/v1/evolutions/${encodeURIComponent(id)}/rollback`,
    { method: 'POST' },
  );
  return dto.rollbackEvolutionId;
}

export async function approveEvolution(id: string): Promise<EvolutionItem> {
  return mapEvolution(
    await request<EvolutionDto>(`/api/v1/evolutions/${encodeURIComponent(id)}/approve`, {
      method: 'POST',
    }),
  );
}

export async function rejectEvolution(id: string): Promise<EvolutionItem> {
  return mapEvolution(
    await request<EvolutionDto>(`/api/v1/evolutions/${encodeURIComponent(id)}/reject`, {
      method: 'POST',
    }),
  );
}

// -- 每日回顾 ----------------------------------------------------------------

export async function fetchReflections(
  page = 1,
  signal?: AbortSignal,
): Promise<PagedResult<ReflectionItem>> {
  const dto = await request<ReflectionPageDto>('/api/v1/reflections', {
    query: { page, pageSize: 20 },
    signal,
  });
  return {
    items: dto.items.map(mapReflection),
    total: dto.total,
    page: dto.page,
    pageSize: dto.pageSize,
  };
}

export async function fetchReflectionSettings(signal?: AbortSignal): Promise<ReflectionSettings> {
  const dto = await request<ReflectionSettingsDto>('/api/v1/reflections/settings', { signal });
  return { dailyNotify: dto.dailyNotify };
}

export async function updateReflectionSettings(dailyNotify: boolean): Promise<ReflectionSettings> {
  const dto = await request<ReflectionSettingsDto>('/api/v1/reflections/settings', {
    method: 'PATCH',
    body: { dailyNotify },
  });
  return { dailyNotify: dto.dailyNotify };
}

export async function generateDailyReflectionNow(): Promise<ReflectionItem | undefined> {
  const dto = await request<ReflectionDto | null>('/api/v1/reflections/daily', {
    method: 'POST',
  });
  return dto ? mapReflection(dto) : undefined;
}
