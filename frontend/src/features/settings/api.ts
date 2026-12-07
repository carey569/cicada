import { download, request } from '../../shared/api/client';
import type { components } from '../../shared/api/schema';
import type { ExportProgress, PushDevice, TestPushOutcome, UsageStats } from './model';

type VapidPublicKeyDto = components['schemas']['VapidPublicKeyOut'];
type CreatePushSubscriptionRequest = components['schemas']['SubscribeIn'];
type PushSubscriptionCreatedDto = components['schemas']['SubscribeOut'];
type PushSubscriptionListPageDto = components['schemas']['Page_SubscriptionOut_'];
type TestPushResultDto = components['schemas']['PushTestOut'];
type UsageStatsDto = components['schemas']['UsageStatsOut'];
type ExportRequest = components['schemas']['ExportRequest'];

const STALE_MS = 7 * 24 * 60 * 60 * 1000;

/** GET /api/v1/push-subscriptions/vapid-public-key */
export async function fetchVapidKey(): Promise<string> {
  const dto = await request<VapidPublicKeyDto>('/api/v1/push-subscriptions/vapid-public-key');
  return dto.publicKey;
}

/** POST /api/v1/push-subscriptions；后端按 endpoint 去重，重复提交无害。 */
export async function createPushSubscription(
  body: CreatePushSubscriptionRequest,
): Promise<{ id: string }> {
  const dto = await request<PushSubscriptionCreatedDto>('/api/v1/push-subscriptions', {
    method: 'POST',
    body,
  });
  return { id: dto.id };
}

/** DELETE /api/v1/push-subscriptions/{subscription_id} */
export async function deletePushSubscription(id: string): Promise<void> {
  await request<null>(`/api/v1/push-subscriptions/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
}

/** GET /api/v1/push-subscriptions：已订阅的设备 */
export async function fetchPushDevices(signal?: AbortSignal): Promise<PushDevice[]> {
  const dto = await request<PushSubscriptionListPageDto>('/api/v1/push-subscriptions', {
    query: { page: 1, pageSize: 100 },
    signal,
  });
  const now = Date.now();
  return dto.items.map((item) => {
    const lastOkAt = item.lastOkAt === null ? undefined : new Date(item.lastOkAt);
    return {
      id: item.id,
      label: item.deviceLabel ?? '未命名设备',
      createdAt: item.createdAt === null ? undefined : new Date(item.createdAt),
      lastOkAt,
      lastError: item.lastError ?? undefined,
      needsAttention:
        item.unhealthy || (lastOkAt !== undefined && now - lastOkAt.getTime() > STALE_MS),
    };
  });
}

/** POST /api/v1/push-subscriptions/test；带 subscriptionId 时只发给本设备 */
export async function sendTestPush(subscriptionId: string | undefined): Promise<TestPushOutcome> {
  const dto = await request<TestPushResultDto>('/api/v1/push-subscriptions/test', {
    method: 'POST',
    body: subscriptionId === undefined ? {} : { subscriptionId },
  });
  return {
    delivered: dto.delivered,
    failed: dto.failed,
    errors: dto.results
      .map((result) => result.error)
      .filter((error): error is string => error !== null && error !== ''),
  };
}

/** GET /api/v1/usage-stats?month=YYYY-MM */
export async function fetchUsageStats(month: string, signal?: AbortSignal): Promise<UsageStats> {
  const dto = await request<UsageStatsDto>('/api/v1/usage-stats', { query: { month }, signal });
  const asrRows = dto.byRole.filter((row) => row.role === 'asr');
  return {
    month: dto.month,
    totalCost: dto.totalCost,
    cacheHitRate: dto.cacheHitRate ?? undefined,
    asr:
      asrRows.length === 0
        ? undefined
        : {
            seconds: asrRows.reduce((sum, row) => sum + row.audioSeconds, 0),
            cost: String(asrRows.reduce((sum, row) => sum + Number(row.cost), 0)),
          },
    models: dto.modelStatus.map((item) => ({
      role: item.role,
      provider: item.provider,
      model: item.model,
      status: item.status,
      ok: item.status === 'ok',
    })),
  };
}

/** POST /api/v1/exports：导出全部数据（zip）。导出前再输一次密码。 */
export async function exportAll(
  password: string,
  signal: AbortSignal,
  onProgress: (progress: ExportProgress) => void,
): Promise<{ blob: Blob; fileName: string | undefined }> {
  const body: ExportRequest = { password };
  return download('/api/v1/exports', {
    method: 'POST',
    body,
    signal,
    onProgress: (loaded, total) => onProgress({ loaded, total }),
  });
}
