import { openDB, type DBSchema, type IDBPDatabase } from 'idb';
import { errorCode, isApiError } from '../../shared/api/errors';
import { setBusy } from '../../shared/lib/busy';
import { setPendingUploadCount } from '../../shared/lib/pending-uploads';
import { newId } from '../../shared/lib/uuid';
import type { NewCapture, PendingCapture } from './model';

/*
 * 离线暂存队列（前端设计 §5.4）：先存本机，再上传。
 * - 按 capturedAt 顺序逐条上传，同一时间只传一条；
 * - 成功：删除本地条目（先等时间线刷新，避免条目闪一下消失）；
 * - 网络错误、超时、5xx：attempts + 1，退避 2 s、4 s、8 s……最长 5 分钟，只要在线就一直重试；
 * - 401：暂停整个队列，登录后继续；
 * - 不可重试的错误：标记 failed，时间线上显示原因和「删除」；
 * - 幂等键保证同一条记录重放多次只会创建一条。
 */

const DB_NAME = 'cicada-offline';
const STORE = 'pendingCaptures';

interface OfflineDb extends DBSchema {
  pendingCaptures: {
    key: string;
    value: PendingCapture;
    indexes: { byCreatedAt: string };
  };
}

/** 队列的存储（生产用 IndexedDB，测试可以用 fake-indexeddb 或内存实现） */
export interface QueueStore {
  getAll(): Promise<PendingCapture[]>;
  put(item: PendingCapture): Promise<void>;
  delete(localId: string): Promise<void>;
}

export function createIdbStore(name = DB_NAME): QueueStore {
  let dbPromise: Promise<IDBPDatabase<OfflineDb>> | undefined;
  const db = (): Promise<IDBPDatabase<OfflineDb>> => {
    dbPromise ??= openDB<OfflineDb>(name, 1, {
      upgrade(database) {
        const store = database.createObjectStore(STORE, { keyPath: 'localId' });
        store.createIndex('byCreatedAt', 'capturedAt');
      },
    });
    return dbPromise;
  };
  return {
    async getAll() {
      return (await db()).getAllFromIndex(STORE, 'byCreatedAt');
    },
    async put(item) {
      await (await db()).put(STORE, item);
    },
    async delete(localId) {
      await (await db()).delete(STORE, localId);
    },
  };
}

export type UploadFn = (
  item: PendingCapture,
  onProgress: (ratio: number) => void,
  signal: AbortSignal,
) => Promise<void>;

export interface OfflineQueueOptions {
  store: QueueStore;
  upload: UploadFn;
  isOnline?: () => boolean;
  now?: () => number;
  /** 入队前检查存储空间，不足时抛出 QueueStorageError */
  checkStorage?: (bytes: number) => Promise<void>;
}

export interface QueueSnapshot {
  items: readonly PendingCapture[];
  /** localId → 上传进度 0–1 */
  progress: Readonly<Record<string, number>>;
  paused: boolean;
}

/** 本机存储空间不足 */
export class QueueStorageError extends Error {
  constructor() {
    super('本机存储空间不足，请先联网上传已有的记录');
    this.name = 'QueueStorageError';
  }
}

/** 不可重试的错误码：再传一次也不会成功 */
export const NON_RETRYABLE_CODES: ReadonlySet<string> = new Set([
  'FILE_TOO_LARGE',
  'UNSUPPORTED_MEDIA_TYPE',
  'AUDIO_TOO_LONG',
  'INVALID_ARGUMENT',
  'PAYLOAD_TOO_LARGE',
  'CONFLICT',
]);

const BASE_DELAY_MS = 2000;
const MAX_DELAY_MS = 5 * 60 * 1000;

/** 第 n 次失败后的等待时间：2 s、4 s、8 s……最长 5 分钟 */
export function backoffDelay(attempts: number): number {
  return Math.min(BASE_DELAY_MS * 2 ** Math.max(0, attempts - 1), MAX_DELAY_MS);
}

function byCapturedAt(a: PendingCapture, b: PendingCapture): number {
  return a.capturedAt.localeCompare(b.capturedAt);
}

export class OfflineQueue {
  private readonly options: OfflineQueueOptions;
  private items: PendingCapture[] = [];
  private progress: Record<string, number> = {};
  private paused = false;
  private loading: Promise<void> | undefined;
  private running: Promise<void> | undefined;
  private rerun = false;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private current: { localId: string; controller: AbortController } | undefined;
  private snapshot: QueueSnapshot = { items: [], progress: {}, paused: false };
  private readonly listeners = new Set<() => void>();
  private readonly uploadListeners = new Set<(item: PendingCapture) => Promise<void> | void>();

  constructor(options: OfflineQueueOptions) {
    this.options = options;
  }

  private now(): number {
    return this.options.now?.() ?? Date.now();
  }

  private isOnline(): boolean {
    return this.options.isOnline?.() ?? true;
  }

  // ---------- 订阅 ----------

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = (): QueueSnapshot => this.snapshot;

  /** 每条上传成功后、删除本地条目之前调用（用来刷新时间线）。 */
  onUploaded(listener: (item: PendingCapture) => Promise<void> | void): () => void {
    this.uploadListeners.add(listener);
    return () => this.uploadListeners.delete(listener);
  }

  private emit(): void {
    this.snapshot = { items: [...this.items], progress: { ...this.progress }, paused: this.paused };
    setPendingUploadCount(this.items.length);
    for (const listener of this.listeners) listener();
  }

  // ---------- 存取 ----------

  /** 从 IndexedDB 读出上次没传完的条目；上次停在 uploading 的（App 被杀）当作待上传。 */
  load(): Promise<void> {
    this.loading ??= (async () => {
      const stored = await this.options.store.getAll();
      const known = new Set(this.items.map((item) => item.localId));
      const restored = stored
        .filter((item) => !known.has(item.localId))
        .map((item): PendingCapture =>
          item.status === 'uploading' ? { ...item, status: 'pending' } : item,
        );
      this.items = [...this.items, ...restored].sort(byCapturedAt);
      this.emit();
    })();
    return this.loading;
  }

  private async save(item: PendingCapture): Promise<void> {
    await this.options.store.put(item);
    const index = this.items.findIndex((existing) => existing.localId === item.localId);
    if (index === -1) this.items = [...this.items, item].sort(byCapturedAt);
    else
      this.items = this.items.map((existing) =>
        existing.localId === item.localId ? item : existing,
      );
    this.emit();
  }

  private async removeItem(localId: string): Promise<void> {
    await this.options.store.delete(localId);
    this.items = this.items.filter((item) => item.localId !== localId);
    delete this.progress[localId];
    this.emit();
  }

  // ---------- 对外操作 ----------

  /** 写入本机队列并立即尝试上传。 */
  async enqueue(input: NewCapture): Promise<PendingCapture> {
    await this.load();
    const bytes = input.kind === 'file' ? input.blob.size : input.text.length * 2;
    await this.options.checkStorage?.(bytes);
    const base: Pick<
      PendingCapture,
      'localId' | 'idempotencyKey' | 'capturedAt' | 'status' | 'attempts'
    > = {
      localId: newId(),
      idempotencyKey: newId(),
      capturedAt: new Date(this.now()).toISOString(),
      status: 'pending',
      attempts: 0,
    };
    const item: PendingCapture =
      input.kind === 'text'
        ? { ...base, kind: 'text', text: input.text }
        : {
            ...base,
            kind: 'file',
            text: input.text,
            blob: input.blob,
            fileName: input.fileName,
            mime: input.mime,
            takenAt: input.takenAt,
          };
    await this.save(item);
    void this.flush();
    return item;
  }

  /** 手动重试（失败的条目，或退避中的条目立即重试）。 */
  async retry(localId: string): Promise<void> {
    const item = this.items.find((existing) => existing.localId === localId);
    if (!item) return;
    await this.save({
      ...item,
      status: 'pending',
      attempts: 0,
      nextAttemptAt: undefined,
      lastErrorCode: undefined,
    });
    await this.flush();
  }

  /** 删除一条本地条目（正在上传时先中止）。 */
  async remove(localId: string): Promise<void> {
    if (this.current?.localId === localId) this.current.controller.abort();
    await this.removeItem(localId);
  }

  pause(): void {
    this.paused = true;
    this.current?.controller.abort();
    this.clearTimer();
    this.emit();
  }

  /** 登录后继续上传。 */
  resume(): void {
    if (!this.paused) return;
    this.paused = false;
    this.emit();
  }

  /** 按顺序上传到期的条目。正在上传时再调用，会在当前一轮结束后再检查一次。 */
  flush(): Promise<void> {
    if (this.running) {
      this.rerun = true;
      return this.running;
    }
    this.running = this.drain().finally(() => {
      this.running = undefined;
    });
    return this.running;
  }

  dispose(): void {
    this.clearTimer();
  }

  // ---------- 内部 ----------

  private async drain(): Promise<void> {
    await this.load();
    do {
      this.rerun = false;
      for (;;) {
        if (this.paused || !this.isOnline()) break;
        const now = this.now();
        const next = this.items.find(
          (item) => item.status === 'pending' && (item.nextAttemptAt ?? 0) <= now,
        );
        if (!next) break;
        await this.uploadOne(next);
      }
    } while (this.rerun);
    this.scheduleRetry();
  }

  private async uploadOne(item: PendingCapture): Promise<void> {
    const controller = new AbortController();
    this.current = { localId: item.localId, controller };
    setBusy('uploading', true);
    this.progress[item.localId] = 0;
    await this.save({ ...item, status: 'uploading' });
    try {
      await this.options.upload(
        item,
        (ratio) => {
          this.progress[item.localId] = ratio;
          this.emit();
        },
        controller.signal,
      );
      for (const listener of this.uploadListeners) {
        try {
          await listener(item);
        } catch {
          // 刷新失败不影响上传结果
        }
      }
      await this.removeItem(item.localId);
    } catch (err) {
      await this.handleFailure(item, err);
    } finally {
      delete this.progress[item.localId];
      this.current = undefined;
      setBusy('uploading', false);
      this.emit();
    }
  }

  private async handleFailure(item: PendingCapture, err: unknown): Promise<void> {
    if (!this.items.some((existing) => existing.localId === item.localId)) return; // 已被删除
    const code = errorCode(err);
    if (code === 'ABORTED') {
      await this.save({ ...item, status: 'pending' });
    } else if (isApiError(err) && err.status === 401) {
      this.paused = true;
      await this.save({ ...item, status: 'pending', lastErrorCode: 'UNAUTHENTICATED' });
    } else if (code !== undefined && NON_RETRYABLE_CODES.has(code)) {
      await this.save({ ...item, status: 'failed', lastErrorCode: code });
    } else {
      const attempts = item.attempts + 1;
      await this.save({
        ...item,
        status: 'pending',
        attempts,
        nextAttemptAt: this.now() + backoffDelay(attempts),
        lastErrorCode: code ?? 'NETWORK_ERROR',
      });
    }
  }

  private clearTimer(): void {
    if (this.timer !== undefined) clearTimeout(this.timer);
    this.timer = undefined;
  }

  /** 退避中的条目到点后自动再试；离线时不定时，由 online 事件触发。 */
  private scheduleRetry(): void {
    this.clearTimer();
    if (this.paused || !this.isOnline()) return;
    const now = this.now();
    const waits = this.items
      .filter((item) => item.status === 'pending' && item.nextAttemptAt !== undefined)
      .map((item) => (item.nextAttemptAt ?? now) - now);
    if (waits.length === 0) return;
    const delay = Math.max(0, Math.min(...waits));
    this.timer = setTimeout(() => {
      this.timer = undefined;
      void this.flush();
    }, delay);
  }
}
