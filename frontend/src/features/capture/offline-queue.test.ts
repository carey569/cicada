import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../shared/api/api-error';
import { getPendingUploadCount } from '../../shared/lib/pending-uploads';
import type { PendingCapture } from './model';
import { backoffDelay, createIdbStore, OfflineQueue, type UploadFn } from './offline-queue';

let dbCounter = 0;
const queues: OfflineQueue[] = [];

/** 每个测试一个独立的 IndexedDB 库（fake-indexeddb），时间可控。 */
function setup(upload: UploadFn, options: { online?: () => boolean } = {}) {
  dbCounter += 1;
  const store = createIdbStore(`cicada-offline-test-${dbCounter}`);
  let now = Date.parse('2026-12-07T10:00:00Z');
  const queue = new OfflineQueue({
    store,
    upload,
    now: () => now,
    isOnline: options.online ?? (() => true),
  });
  queues.push(queue);
  return {
    queue,
    store,
    advance: (ms: number) => {
      now += ms;
    },
  };
}

afterEach(() => {
  for (const queue of queues.splice(0)) queue.dispose();
});

describe('OfflineQueue', () => {
  it('入队后立即上传，成功后删除本地条目', async () => {
    const upload = vi.fn<UploadFn>(() => Promise.resolve());
    const { queue, store } = setup(upload);
    await queue.enqueue({ kind: 'text', text: '明天交周报' });
    await queue.flush();
    expect(upload).toHaveBeenCalledTimes(1);
    expect(upload.mock.calls[0]?.[0]).toMatchObject({ kind: 'text', text: '明天交周报' });
    expect(queue.getSnapshot().items).toEqual([]);
    expect(await store.getAll()).toEqual([]);
    expect(getPendingUploadCount()).toBe(0);
  });

  it('离线时只存本机，按记录时间顺序逐条上传', async () => {
    let online = false;
    const order: string[] = [];
    const upload = vi.fn<UploadFn>((item) => {
      order.push(item.text ?? '');
      return Promise.resolve();
    });
    const { queue, store, advance } = setup(upload, { online: () => online });
    await queue.enqueue({ kind: 'text', text: '第一条' });
    advance(1000);
    await queue.enqueue({
      kind: 'file',
      blob: new Blob(['x'], { type: 'image/jpeg' }),
      fileName: 'a.jpg',
      mime: 'image/jpeg',
      text: '第二条',
    });
    await queue.flush();
    expect(upload).not.toHaveBeenCalled();
    expect((await store.getAll()).map((item) => item.text)).toEqual(['第一条', '第二条']);
    expect(getPendingUploadCount()).toBe(2);

    online = true;
    await queue.flush();
    expect(order).toEqual(['第一条', '第二条']);
    expect(queue.getSnapshot().items).toEqual([]);
  });

  it('网络错误时退避重试，幂等键在重放时保持不变', async () => {
    const keys: string[] = [];
    let fail = true;
    const upload = vi.fn<UploadFn>((item) => {
      keys.push(item.idempotencyKey);
      return fail
        ? Promise.reject(new ApiError('NETWORK_ERROR', '网络连接失败', 0))
        : Promise.resolve();
    });
    const { queue, advance } = setup(upload);
    await queue.enqueue({ kind: 'text', text: '记一下' });
    await queue.flush();

    const [item] = queue.getSnapshot().items;
    expect(item).toMatchObject({ status: 'pending', attempts: 1, lastErrorCode: 'NETWORK_ERROR' });
    expect(item?.nextAttemptAt).toBe(Date.parse('2026-12-07T10:00:00Z') + backoffDelay(1));

    // 还没到退避时间：不重试
    await queue.flush();
    expect(upload).toHaveBeenCalledTimes(1);

    fail = false;
    advance(backoffDelay(1));
    await queue.flush();
    expect(upload).toHaveBeenCalledTimes(2);
    expect(keys[0]).toBe(keys[1]);
    expect(queue.getSnapshot().items).toEqual([]);
  });

  it('退避时间翻倍，最长 5 分钟', () => {
    expect([1, 2, 3, 4].map(backoffDelay)).toEqual([2000, 4000, 8000, 16000]);
    expect(backoffDelay(20)).toBe(300_000);
  });

  it('不可重试的错误标记为失败，不再自动上传', async () => {
    const upload = vi.fn<UploadFn>(() =>
      Promise.reject(new ApiError('UNSUPPORTED_MEDIA_TYPE', '不支持', 415)),
    );
    const { queue, advance } = setup(upload);
    await queue.enqueue({
      kind: 'file',
      blob: new Blob(['x']),
      fileName: 'a.exe',
      mime: 'application/octet-stream',
    });
    await queue.flush();
    expect(queue.getSnapshot().items[0]).toMatchObject({
      status: 'failed',
      lastErrorCode: 'UNSUPPORTED_MEDIA_TYPE',
    });
    advance(600_000);
    await queue.flush();
    expect(upload).toHaveBeenCalledTimes(1);
  });

  it('401 时暂停整个队列，恢复后继续', async () => {
    let authenticated = false;
    const upload = vi.fn<UploadFn>(() =>
      authenticated
        ? Promise.resolve()
        : Promise.reject(new ApiError('UNAUTHENTICATED', '未登录', 401)),
    );
    const { queue } = setup(upload);
    await queue.enqueue({ kind: 'text', text: 'a' });
    await queue.enqueue({ kind: 'text', text: 'b' });
    await queue.flush();
    expect(upload).toHaveBeenCalledTimes(1);
    expect(queue.getSnapshot().paused).toBe(true);
    expect(queue.getSnapshot().items).toHaveLength(2);

    authenticated = true;
    queue.resume();
    await queue.flush();
    expect(upload).toHaveBeenCalledTimes(3);
    expect(queue.getSnapshot().items).toEqual([]);
  });

  it('重新打开时恢复上次没传完的条目，停在「上传中」的当作待上传', async () => {
    dbCounter += 1;
    const name = `cicada-offline-test-${dbCounter}`;
    const store = createIdbStore(name);
    const stuck: PendingCapture = {
      localId: 'l1',
      idempotencyKey: 'k1',
      kind: 'text',
      text: 'App 被杀掉前的记录',
      capturedAt: '2026-12-07T09:00:00.000Z',
      status: 'uploading',
      attempts: 0,
    };
    await store.put(stuck);

    const upload = vi.fn<UploadFn>(() => Promise.resolve());
    const queue = new OfflineQueue({ store: createIdbStore(name), upload, isOnline: () => false });
    queues.push(queue);
    await queue.load();
    expect(queue.getSnapshot().items).toEqual([{ ...stuck, status: 'pending' }]);
  });

  it('上传成功后先通知刷新时间线，再删除本地条目', async () => {
    const events: string[] = [];
    const upload = vi.fn<UploadFn>(() => Promise.resolve());
    const { queue } = setup(upload);
    queue.onUploaded(() => {
      events.push(`uploaded:${queue.getSnapshot().items.length}`);
    });
    await queue.enqueue({ kind: 'text', text: 'a' });
    await queue.flush();
    expect(events).toEqual(['uploaded:1']);
    expect(queue.getSnapshot().items).toEqual([]);
  });

  it('手动重试失败的条目、删除条目', async () => {
    let fail = true;
    const upload = vi.fn<UploadFn>(() =>
      fail ? Promise.reject(new ApiError('INVALID_ARGUMENT', '参数错误', 400)) : Promise.resolve(),
    );
    const { queue, store } = setup(upload);
    const first = await queue.enqueue({ kind: 'text', text: 'a' });
    const second = await queue.enqueue({ kind: 'text', text: 'b' });
    await queue.flush();
    expect(queue.getSnapshot().items.map((item) => item.status)).toEqual(['failed', 'failed']);

    await queue.remove(second.localId);
    fail = false;
    await queue.retry(first.localId);
    expect(queue.getSnapshot().items).toEqual([]);
    expect(await store.getAll()).toEqual([]);
  });
});
