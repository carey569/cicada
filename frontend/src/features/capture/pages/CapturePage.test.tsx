import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { setUserTimeZone } from '../../../shared/lib/timezone';
import { ok } from '../../../test/envelope';
import { jpegWithExif } from '../../../test/exif-jpeg';
import { recordDto } from '../../../test/fixtures';
import { renderRoutes } from '../../../test/render';
import { server } from '../../../test/server';
import { useOfflineSync } from '../hooks/useOfflineSync';
import { DRAFT_KEY } from '../hooks/useCaptureDraft';
import { CapturePage } from './CapturePage';

// 压缩换成固定的小文件，好区分「压缩后上传」和「原图上传」
vi.mock('../../../shared/lib/compress-image', () => ({
  compressImage: () => Promise.resolve(new Blob(['small'], { type: 'image/jpeg' })),
}));

function CaptureWithSync() {
  useOfflineSync();
  return <CapturePage />;
}

function textRecord(id: string, text: string, status: 'pending' | 'failed' = 'pending') {
  return recordDto({ id, rawText: text, status });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('CapturePage', () => {
  it('保存后时间线立刻出现本机条目，上传成功后换成服务端条目', async () => {
    const user = userEvent.setup();
    const serverRecords: unknown[] = [];
    let received: unknown;
    server.use(
      http.get('*/api/v1/records', () =>
        ok({ items: serverRecords, total: serverRecords.length, page: 1, pageSize: 20 }),
      ),
      http.post('*/api/v1/records', async ({ request }) => {
        received = { body: await request.json(), key: request.headers.get('Idempotency-Key') };
        serverRecords.push(textRecord('101', '明天上午九点开会'));
        return ok(textRecord('101', '明天上午九点开会'), 201);
      }),
    );
    renderRoutes([{ path: '/', element: <CaptureWithSync /> }], '/');
    expect(
      await screen.findByText('还没有记录。写点什么，或者点「点击录音」说几句。'),
    ).toBeInTheDocument();

    const input = screen.getByRole('textbox', { name: '记录内容' });
    await user.type(input, '明天上午九点开会');
    await user.click(screen.getByRole('button', { name: '保存' }));

    // 写入本机队列（IndexedDB）成功后才清空草稿
    await waitFor(() => expect(input).toHaveValue(''));
    const timelineEntry = await screen.findByRole('link', { name: /明天上午九点开会/ });
    expect(timelineEntry).toHaveAttribute('href', '/library/101');
    expect(within(timelineEntry).getByText('处理中…')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: '本机待上传' })).not.toBeInTheDocument(),
    );
    expect(received).toMatchObject({ body: { text: '明天上午九点开会' } });
    expect(localStorage.getItem(DRAFT_KEY)).toBeNull();
  });

  it('离线时保存，联网后自动上传', async () => {
    const user = userEvent.setup();
    let online = false;
    vi.spyOn(navigator, 'onLine', 'get').mockImplementation(() => online);
    const posted: string[] = [];
    server.use(
      http.get('*/api/v1/records', () => ok({ items: [], total: 0, page: 1, pageSize: 20 })),
      http.post('*/api/v1/records', async ({ request }) => {
        const body: unknown = await request.json();
        if (
          typeof body === 'object' &&
          body !== null &&
          'text' in body &&
          typeof body.text === 'string'
        ) {
          posted.push(body.text);
        }
        return ok(textRecord('7', '离线记的'), 201);
      }),
    );
    renderRoutes([{ path: '/', element: <CaptureWithSync /> }], '/');
    await user.type(screen.getByRole('textbox', { name: '记录内容' }), '离线记的');
    await user.click(screen.getByRole('button', { name: '保存' }));

    const pending = await screen.findByRole('region', { name: '本机待上传' });
    expect(within(pending).getByText('离线记的')).toBeInTheDocument();
    expect(within(pending).getByText('待上传')).toBeInTheDocument();
    expect(screen.getByText('待上传 1')).toBeInTheDocument();
    expect(posted).toEqual([]);

    online = true;
    window.dispatchEvent(new Event('online'));
    await waitFor(() => expect(posted).toEqual(['离线记的']));
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: '本机待上传' })).not.toBeInTheDocument(),
    );
  });

  it('处理失败的记录可以重试', async () => {
    const user = userEvent.setup();
    let retried = false;
    server.use(
      http.get('*/api/v1/records', () =>
        ok({
          items: [
            recordDto({
              id: '9',
              kind: 'audio',
              rawText: '语音备忘',
              status: retried ? 'pending' : 'failed',
              retryable: !retried,
              error: retried ? null : { code: 'AUDIO_TOO_LONG', message: '录音超过 20 分钟' },
            }),
          ],
          total: 1,
          page: 1,
          pageSize: 20,
        }),
      ),
      http.post('*/api/v1/records/9/retry', () => {
        retried = true;
        return ok(textRecord('9', '语音备忘'));
      }),
    );
    renderRoutes([{ path: '/', element: <CapturePage /> }], '/');
    expect(await screen.findByText('处理失败：录音太长（不能超过 20 分钟）')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '重试' }));
    expect(await screen.findByText('处理中…')).toBeInTheDocument();
    expect(retried).toBe(true);
  });

  it('选文件时可以一次选多张照片：去掉选错的，每张存成一条记录并带上说明', async () => {
    const user = userEvent.setup();
    // jsdom 没有 createObjectURL / revokeObjectURL
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      value: (file: File) => `blob:${file.name}`,
    });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: () => undefined });
    const uploads: { name: string | undefined; caption: unknown; takenAt: unknown }[] = [];
    server.use(
      http.get('*/api/v1/records', () => ok({ items: [], total: 0, page: 1, pageSize: 20 })),
      http.post('*/api/v1/records/files', async ({ request }) => {
        const form = await request.formData();
        const file = form.get('file');
        // MSW 解析出的是 Node 的 File，不是 jsdom 的 File，不能用 instanceof
        uploads.push({
          name: typeof file === 'string' ? undefined : file?.name,
          caption: form.get('caption'),
          takenAt: form.get('takenAt'),
        });
        return ok(recordDto({ id: String(100 + uploads.length), kind: 'image' }), 201);
      }),
    );
    const { container } = renderRoutes([{ path: '/', element: <CaptureWithSync /> }], '/');
    const picker = container.querySelector<HTMLInputElement>('input[type="file"]:not([capture])');
    if (!picker) throw new Error('找不到选文件的 input');
    expect(picker).toHaveAttribute('multiple');

    // 第一张带 EXIF 拍摄时间：压缩前读出来，和照片一起上传
    const exif = jpegWithExif({
      exif: [
        { tag: 0x9003, value: '2026:12:05 10:02:33' },
        { tag: 0x9011, value: '+08:00' },
      ],
    });
    const photos = [
      new File([exif], 'a.jpg', { type: 'image/jpeg' }),
      ...['b.jpg', 'c.jpg'].map((name) => new File(['x'], name, { type: 'image/jpeg' })),
    ];
    await user.upload(picker, photos);

    const sheet = await screen.findByRole('dialog', { name: '保存附件（3 个）' });
    expect(within(sheet).getAllByRole('img')).toHaveLength(3);
    await user.click(within(sheet).getByRole('button', { name: '移除第 2 个' }));
    expect(screen.getByRole('dialog', { name: '保存附件（2 个）' })).toBeInTheDocument();
    expect(
      within(sheet).getByText('每个文件存成一条记录，说明会加到每一条上。'),
    ).toBeInTheDocument();

    await user.type(within(sheet).getByLabelText('加一段说明（可选）'), '出差发票');
    await user.click(within(sheet).getByRole('button', { name: '保存' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() =>
      expect(uploads).toEqual([
        { name: 'a.jpg', caption: '出差发票', takenAt: '2026-12-05T10:02:33+08:00' },
        { name: 'c.jpg', caption: '出差发票', takenAt: null },
      ]),
    );
  });

  it('勾选「原图」时照片不压缩、原样上传；不勾选时上传压缩后的', async () => {
    const user = userEvent.setup();
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      value: (file: File) => `blob:${file.name}`,
    });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: () => undefined });
    const uploads: { name: string | undefined; size: number | undefined }[] = [];
    server.use(
      http.get('*/api/v1/records', () => ok({ items: [], total: 0, page: 1, pageSize: 20 })),
      http.post('*/api/v1/records/files', async ({ request }) => {
        const file = (await request.formData()).get('file');
        uploads.push(
          typeof file === 'string' || file === null
            ? { name: undefined, size: undefined }
            : { name: file.name, size: file.size },
        );
        return ok(recordDto({ id: String(200 + uploads.length), kind: 'image' }), 201);
      }),
    );
    const { container } = renderRoutes([{ path: '/', element: <CaptureWithSync /> }], '/');
    const picker = container.querySelector<HTMLInputElement>('input[type="file"]:not([capture])');
    if (!picker) throw new Error('找不到选文件的 input');
    const original = new File(['原图的内容很长很长'], 'IMG_1.png', { type: 'image/png' });

    await user.upload(picker, original);
    const sheet = await screen.findByRole('dialog', { name: '保存附件' });
    const checkbox = within(sheet).getByRole('checkbox', { name: /原图/ });
    expect(checkbox).not.toBeChecked();
    await user.click(checkbox);
    expect(
      within(sheet).getByText('不压缩，保留拍摄信息和定位，占用的流量和空间更多'),
    ).toBeVisible();
    await user.click(within(sheet).getByRole('button', { name: '保存' }));
    await waitFor(() => expect(uploads).toEqual([{ name: 'IMG_1.png', size: original.size }]));

    // 下次默认沿用原图；取消勾选后上传压缩后的
    await user.upload(picker, new File(['另一张'], 'IMG_2.png', { type: 'image/png' }));
    const next = await screen.findByRole('dialog', { name: '保存附件' });
    const again = within(next).getByRole('checkbox', { name: /原图/ });
    expect(again).toBeChecked();
    await user.click(again);
    await user.click(within(next).getByRole('button', { name: '保存' }));
    await waitFor(() => expect(uploads[1]).toEqual({ name: 'IMG_2.jpg', size: 5 }));
  });

  it('输入内容是单个链接时提示「将保存为链接」', async () => {
    const user = userEvent.setup();
    server.use(
      http.get('*/api/v1/records', () => ok({ items: [], total: 0, page: 1, pageSize: 20 })),
    );
    renderRoutes([{ path: '/', element: <CapturePage /> }], '/');
    await user.type(screen.getByRole('textbox', { name: '记录内容' }), 'https://example.com/a');
    expect(screen.getByText('将保存为链接')).toBeInTheDocument();
  });

  it('识别出的提醒可以撤销；提醒建议点「设为提醒」后调用采纳接口', async () => {
    const user = userEvent.setup();
    let accepted = false;
    let cancelled = false;
    const record = () =>
      recordDto({
        id: '12',
        rawText: '下周三下午三点体检，记得空腹',
        status: 'ready',
        reminders: [
          {
            reminderId: '45',
            title: '体检',
            status: cancelled ? 'cancelled' : 'active',
            fireAt: '2026-12-16T07:00:00Z',
            nextFireAt: cancelled ? null : '2026-12-16T07:00:00Z',
            rrule: null,
            auto: true,
          },
        ],
        reminderSuggestions: [
          {
            id: 'a1b2',
            title: '空腹准备',
            fireAt: '2026-12-15T13:00:00Z',
            rrule: null,
            nextFireAt: accepted ? null : '2026-12-15T13:00:00Z',
            note: '',
            confidence: 0.6,
            evidence: '记得空腹',
            reason: null,
            accepted,
            reminderId: accepted ? '46' : null,
          },
        ],
      });
    server.use(
      http.get('*/api/v1/records', () =>
        ok({ items: [record()], total: 1, page: 1, pageSize: 20 }),
      ),
      http.delete('*/api/v1/reminders/45', () => {
        cancelled = true;
        return ok(null);
      }),
      http.post('*/api/v1/records/12/reminder-suggestions/a1b2/accept', () => {
        accepted = true;
        return ok(record());
      }),
    );
    renderRoutes([{ path: '/', element: <CapturePage /> }], '/');

    await user.click(await screen.findByRole('button', { name: '撤销' }));
    expect(await screen.findByText('已撤销')).toBeInTheDocument();
    expect(cancelled).toBe(true);

    expect(screen.getByText(/要设个提醒吗？/)).toHaveTextContent('空腹准备');
    await user.click(screen.getByRole('button', { name: '设为提醒' }));
    await waitFor(() => expect(accepted).toBe(true));
    // 采纳后建议卡片消失（对应的提醒出现在 reminders 里）
    await waitFor(() => expect(screen.queryByText(/要设个提醒吗？/)).not.toBeInTheDocument());
  });

  it('提醒建议显示按规则算出的时间，不用模型换算的农历日期', async () => {
    setUserTimeZone('Asia/Shanghai');
    const record = recordDto({
      id: '13',
      rawText: '爸爸生日是农历三月廿九',
      status: 'ready',
      reminderSuggestions: [
        {
          id: 'c3d4',
          title: '爸爸农历生日',
          // 模型把三月廿九算成了 4 月 25 日，按规则是 5 月 5 日
          fireAt: '2099-04-25T00:00:00Z',
          rrule: 'FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=3;BYMONTHDAY=29',
          nextFireAt: '2099-05-05T00:00:00Z',
          note: '',
          confidence: 0.6,
          evidence: '爸爸生日是农历三月廿九',
          reason: null,
          accepted: false,
          reminderId: null,
        },
      ],
    });
    server.use(
      http.get('*/api/v1/records', () => ok({ items: [record], total: 1, page: 1, pageSize: 20 })),
    );
    renderRoutes([{ path: '/', element: <CapturePage /> }], '/');
    const card = await screen.findByText(/要设个提醒吗？/);
    expect(card).toHaveTextContent('2099/05/05 08:00');
    expect(card).not.toHaveTextContent('04/25');
    setUserTimeZone(undefined);
  });
});
