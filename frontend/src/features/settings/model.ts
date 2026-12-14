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

/** 用设备令牌同步照片的设备（iPhone 相册同步 App）。 */
export interface SyncDevice {
  id: string;
  name: string;
  createdAt: Date;
  lastUsedAt: Date | undefined;
  /** 超过 3 天没联系服务器时是几天（签名过期、App 被划掉）；正常时为 undefined */
  idleDays: number | undefined;
}
