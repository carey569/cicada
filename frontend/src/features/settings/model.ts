/**
 * 推送状态：
 * - unsupported：浏览器不支持网页推送
 * - needs-install：iOS 未添加到主屏幕（Safari 标签页里订阅不了）
 * - default：还没开启
 * - denied：通知权限被拒绝
 * - subscribed：本设备已开启
 */
export type PushStatus = 'unsupported' | 'needs-install' | 'default' | 'denied' | 'subscribed';

export interface PushDevice {
  id: string;
  label: string;
  createdAt: Date | undefined;
  lastOkAt: Date | undefined;
  lastError: string | undefined;
  /** 服务端标记不健康，或超过 7 天没有成功送达：提示在那台设备上重新开启推送 */
  needsAttention: boolean;
}

export interface TestPushOutcome {
  delivered: number;
  failed: number;
  errors: string[];
}

export interface ModelStatusItem {
  role: string;
  provider: string;
  model: string;
  ok: boolean;
  status: string;
}

export interface UsageStats {
  month: string;
  totalCost: string;
  cacheHitRate: number | undefined;
  asr: { seconds: number; cost: string } | undefined;
  models: ModelStatusItem[];
}

export interface ExportProgress {
  loaded: number;
  total: number | undefined;
}

/** 用设备令牌登录的 iPhone App。 */
export interface SyncDevice {
  id: string;
  name: string;
  /** full：完整的 App；photoSyncOnly：旧版只能同步照片的 App */
  access: 'full' | 'photoSyncOnly';
  createdAt: Date;
  lastUsedAt: Date | undefined;
  /** App 里的「自动同步」是否开着 */
  photoSyncEnabled: boolean;
  lastSyncedAt: Date | undefined;
  /** 开着自动同步、超过 3 天没同步时是几天（签名过期、App 被划掉）；其它情况为 undefined */
  idleDays: number | undefined;
}
