export type MemoryKind = 'fact' | 'preference' | 'goal' | 'person' | 'habit_pattern' | 'value';
export type MemoryStatus = 'active' | 'dormant' | 'superseded' | 'retracted';
export type ProfileSectionKey =
  'basic' | 'work' | 'relations' | 'health' | 'interests' | 'goals' | 'preferences' | 'values';
export type GuidelineScope = 'global' | 'chat' | 'capture' | 'reminder' | 'reflection' | 'decision';
export type GuidelineStatus = 'proposed' | 'active' | 'retired' | 'rejected';
export type EvolutionStatus = 'proposed' | 'applied' | 'rejected' | 'rolled_back';
export type EvolutionImportance = 'minor' | 'major';

export const MEMORY_KIND_LABELS: Readonly<Record<MemoryKind, string>> = {
  fact: '事实',
  preference: '偏好',
  goal: '目标',
  person: '人际',
  habit_pattern: '作息习惯',
  value: '价值观',
};

export const PROFILE_SECTION_LABELS: Readonly<Record<ProfileSectionKey, string>> = {
  basic: '基本信息',
  work: '工作与项目',
  relations: '家庭与人际',
  health: '健康与作息',
  interests: '兴趣',
  goals: '目标',
  preferences: '偏好与沟通风格',
  values: '价值观与决策倾向',
};

export const GUIDELINE_SCOPE_LABELS: Readonly<Record<GuidelineScope, string>> = {
  global: '全局',
  chat: '问答',
  capture: '记录整理',
  reminder: '提醒',
  reflection: '回顾',
  decision: '决策',
};

export const EVOLUTION_STATUS_LABELS: Readonly<Record<EvolutionStatus, string>> = {
  proposed: '待确认',
  applied: '已生效',
  rejected: '已拒绝',
  rolled_back: '已回滚',
};

export interface MemorySourceRef {
  type: string;
  id: string;
  quote: string;
}

export interface MemoryItem {
  id: string;
  kind: MemoryKind;
  section: ProfileSectionKey;
  subject: string | undefined;
  content: string;
  confidence: number;
  importance: number;
  status: MemoryStatus;
  pinned: boolean;
  sourceRefs: MemorySourceRef[];
  accessCount: number;
  createdBy: string;
  updatedAt: Date | undefined;
}

export interface ProfileItem {
  text: string;
  memoryIds: string[];
}

export interface ProfileSection {
  key: ProfileSectionKey;
  title: string;
  body: string;
  locked: boolean;
  items: ProfileItem[];
}

export interface ProfileView {
  id: string | undefined;
  version: number;
  createdAt: Date;
  createdBy: string;
  reason: string;
  diffMd: string | undefined;
  sections: ProfileSection[];
}

export interface ProfileVersionSummary {
  id: string;
  version: number;
  createdAt: Date;
  createdBy: string;
  reason: string;
  diffMd: string | undefined;
}

export interface GuidelineItem {
  id: string;
  scope: GuidelineScope;
  content: string;
  source: string;
  status: GuidelineStatus;
  createdAt: Date | undefined;
  activatedAt: Date | undefined;
}

export interface EvolutionItem {
  id: string;
  mechanism: string;
  action: string;
  targetType: string;
  targetId: string;
  status: EvolutionStatus;
  importance: EvolutionImportance;
  summary: string;
  reason: string;
  createdAt: Date | undefined;
  rollbackable: boolean;
}

export interface ReflectionItem {
  id: string;
  period: string;
  periodStart: string;
  periodEnd: string;
  contentMd: string;
  recordId: string | undefined;
  notified: boolean;
  createdAt: Date;
}

export interface ReflectionSettings {
  dailyNotify: boolean;
}

export interface PagedResult<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
}
