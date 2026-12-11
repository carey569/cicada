import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';
import { dismissToast, getToasts } from '../../../shared/lib/toast';
import { setUserTimeZone } from '../../../shared/lib/timezone';
import { fail, ok } from '../../../test/envelope';
import { recordDto } from '../../../test/fixtures';
import { renderRoutes } from '../../../test/render';
import { server } from '../../../test/server';
import { RecordDetailPage } from './RecordDetailPage';
import { AlbumDetailPage } from './AlbumDetailPage';
import { AlbumListPage } from './AlbumListPage';

const ROUTES = [
  { path: '/library/albums', element: <AlbumListPage /> },
  { path: '/library/albums/:albumId', element: <AlbumDetailPage /> },
  { path: '/library/:recordId', element: <RecordDetailPage /> },
];

function albumSummary(id: string, title: string, coverRecordId: string | null = '11') {
  return {
    id,
    title,
    summary: '',
    startedAt: '2026-12-01T02:00:00Z',
    endedAt: '2026-12-03T02:00:00Z',
    photoCount: 3,
    coverRecordId,
  };
}

function albumDetail(photos = defaultPhotos()) {
  return {
    id: '7',
    title: '杭州出差',
    summary: '周会白板和西湖合影',
    titleByUser: false,
    startedAt: '2026-12-01T02:00:00Z',
    endedAt: '2026-12-01T09:00:00Z',
    photos,
  };
}

function defaultPhotos() {
  return [
    { recordId: '11', title: '白板', shotAt: '2026-12-01T02:00:00Z', duplicates: ['12', '13'] },
    { recordId: '14', title: '合影', shotAt: '2026-12-01T09:00:00Z', duplicates: [] },
  ];
}

function toastMessages(): string[] {
  return getToasts().map((toast) => toast.message);
}

afterEach(() => {
  setUserTimeZone(undefined);
  for (const toast of getToasts()) dismissToast(toast.id);
});

describe('AlbumListPage', () => {
  it('显示相册的封面、标题、时间范围和张数', async () => {
    setUserTimeZone('Asia/Shanghai');
    server.use(
      http.get('*/api/v1/albums', () =>
        ok({
          items: [albumSummary('7', '杭州出差'), albumSummary('8', '没有封面', null)],
          total: 2,
          page: 1,
          pageSize: 20,
          organizing: false,
        }),
      ),
    );
    renderRoutes(ROUTES, '/library/albums');
    const list = await screen.findByRole('list', { name: '相册列表' });
    const first = within(list).getByRole('link', { name: /杭州出差/ });
    expect(first).toHaveAttribute('href', '/library/albums/7');
    expect(within(first).getByText(/12月1日 – 12月3日 · 3 张/)).toBeInTheDocument();
    expect(first.querySelector('img')).toHaveAttribute(
      'src',
      expect.stringMatching(/\/api\/v1\/records\/11\/thumbnail$/),
    );
    expect(
      within(list)
        .getByRole('link', { name: /没有封面/ })
        .querySelector('img'),
    ).toBeNull();
  });

  it('点「现在整理」入队整理任务；整理中按钮不可点，整理完自动显示新相册', async () => {
    const user = userEvent.setup();
    let organizing = false;
    let posted = 0;
    server.use(
      http.get('*/api/v1/albums', () =>
        ok({
          items: organizing ? [] : posted > 0 ? [albumSummary('7', '杭州出差')] : [],
          total: organizing || posted === 0 ? 0 : 1,
          page: 1,
          pageSize: 20,
          organizing,
        }),
      ),
      http.post('*/api/v1/albums/organize', () => {
        posted += 1;
        organizing = true;
        return ok({ queued: true }, 202);
      }),
    );
    renderRoutes(ROUTES, '/library/albums');
    expect(
      await screen.findByText('还没有相册。照片每天夜里会自动整理，也可以点「现在整理」。'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '现在整理' }));
    expect(await screen.findByRole('button', { name: '整理中…' })).toBeDisabled();
    expect(screen.getByText('正在整理，稍等一会儿…')).toBeInTheDocument();
    expect(toastMessages()).toContain('开始整理，整理好的相册会出现在这里');
    expect(posted).toBe(1);

    organizing = false;
    expect(await screen.findByRole('link', { name: /杭州出差/ }, { timeout: 6000 })).toBeVisible();
    expect(screen.getByRole('button', { name: '现在整理' })).toBeEnabled();
  }, 10_000);
});

describe('AlbumDetailPage', () => {
  it('显示摘要和照片，相似照片折叠在最早那张下面，可以展开', async () => {
    const user = userEvent.setup();
    server.use(http.get('*/api/v1/albums/7', () => ok(albumDetail())));
    renderRoutes(ROUTES, '/library/albums/7');

    expect(await screen.findByRole('heading', { name: '杭州出差' })).toBeInTheDocument();
    expect(screen.getByText('周会白板和西湖合影')).toBeInTheDocument();
    expect(screen.getByText(/· 2 张/)).toBeInTheDocument();
    const grid = screen.getByRole('list', { name: '相册里的照片' });
    expect(within(grid).getAllByRole('link')).toHaveLength(2);
    expect(within(grid).getByRole('link', { name: '白板' })).toHaveAttribute('href', '/library/11');

    await user.click(within(grid).getByRole('button', { name: '展开 2 张相似照片' }));
    expect(within(grid).getAllByRole('link')).toHaveLength(4);
    expect(within(grid).getByRole('link', { name: '「白板」的相似照片 2' })).toHaveAttribute(
      'href',
      '/library/13',
    );
    await user.click(within(grid).getByRole('button', { name: '收起 2 张相似照片' }));
    expect(within(grid).getAllByRole('link')).toHaveLength(2);
  });

  it('改名后显示新标题', async () => {
    const user = userEvent.setup();
    let body: unknown;
    let current = albumDetail();
    server.use(
      http.get('*/api/v1/albums/7', () => ok(current)),
      http.patch('*/api/v1/albums/7', async ({ request }) => {
        body = await request.json();
        current = { ...current, title: '出差', titleByUser: true };
        return ok(current);
      }),
    );
    renderRoutes(ROUTES, '/library/albums/7');
    await user.click(await screen.findByRole('button', { name: '编辑标题' }));
    const input = screen.getByRole('textbox', { name: '标题' });
    expect(input).toHaveAttribute('maxlength', '30');
    await user.clear(input);
    await user.type(input, '出差');
    await user.click(screen.getByRole('button', { name: '保存' }));
    expect(await screen.findByRole('heading', { name: '出差' })).toBeInTheDocument();
    expect(body).toEqual({ title: '出差' });
  });

  it('编辑模式下移出照片；移出最后一张时回到相册列表', async () => {
    const user = userEvent.setup();
    let photos = defaultPhotos();
    const removed: string[] = [];
    server.use(
      http.get('*/api/v1/albums', () =>
        ok({ items: [], total: 0, page: 1, pageSize: 20, organizing: false }),
      ),
      http.get('*/api/v1/albums/7', () => ok(albumDetail(photos))),
      http.delete('*/api/v1/albums/7/photos/:recordId', ({ params }) => {
        const recordId = String(params.recordId);
        removed.push(recordId);
        const target = photos.find((p) => p.recordId === recordId);
        photos = photos.filter((p) => p.recordId !== recordId);
        return ok({
          removed: [recordId, ...(target?.duplicates ?? [])],
          albumDeleted: photos.length === 0,
        });
      }),
    );
    renderRoutes(ROUTES, '/library/albums/7');
    await screen.findByRole('heading', { name: '杭州出差' });
    expect(screen.queryByRole('button', { name: /移出相册/ })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '管理' }));
    await user.click(screen.getByRole('button', { name: '把「白板」移出相册' }));
    await waitFor(() => expect(toastMessages()).toContain('已移出 3 张（含相似照片）'));
    await waitFor(() =>
      expect(screen.queryByRole('link', { name: '白板' })).not.toBeInTheDocument(),
    );

    await user.click(screen.getByRole('button', { name: '把「合影」移出相册' }));
    expect(
      await screen.findByText('还没有相册。照片每天夜里会自动整理，也可以点「现在整理」。'),
    ).toBeInTheDocument();
    expect(removed).toEqual(['11', '14']);
    expect(toastMessages()).toContain('照片都移出了，相册已删除');
  });

  it('解散前要确认，解散后回到相册列表', async () => {
    const user = userEvent.setup();
    let dissolved = false;
    server.use(
      http.get('*/api/v1/albums', () =>
        ok({ items: [], total: 0, page: 1, pageSize: 20, organizing: false }),
      ),
      http.get('*/api/v1/albums/7', () => ok(albumDetail())),
      http.delete('*/api/v1/albums/7', () => {
        dissolved = true;
        return ok({ id: '7', photos: 4 });
      }),
    );
    renderRoutes(ROUTES, '/library/albums/7');
    await user.click(await screen.findByRole('button', { name: '管理' }));
    await user.click(screen.getByRole('button', { name: '解散相册' }));
    const dialog = screen.getByRole('alertdialog', { name: '解散这个相册？' });
    expect(within(dialog).getByText('照片还在库里，以后不会再自动归进相册。')).toBeVisible();
    await user.click(within(dialog).getByRole('button', { name: '解散' }));
    expect(
      await screen.findByText('还没有相册。照片每天夜里会自动整理，也可以点「现在整理」。'),
    ).toBeInTheDocument();
    expect(dissolved).toBe(true);
  });

  it('相册不存在时提示并给出返回链接', async () => {
    server.use(http.get('*/api/v1/albums/9', () => fail('ALBUM_NOT_FOUND', 404)));
    renderRoutes(ROUTES, '/library/albums/9');
    expect(await screen.findByText('相册不存在或已解散')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '回到相册列表' })).toHaveAttribute(
      'href',
      '/library/albums',
    );
  });
});

describe('RecordDetailPage 的拍摄时间和相册', () => {
  it('照片记录显示拍摄时间和所在相册的链接', async () => {
    setUserTimeZone('Asia/Shanghai');
    server.use(
      http.get('*/api/v1/records/11', () =>
        ok({
          ...recordDto({
            id: '11',
            kind: 'image',
            title: '白板',
            status: 'ready',
            takenAt: '2026-12-01T02:00:00Z',
            album: { id: '7', title: '杭州出差' },
          }),
          content: '',
          contentOffset: 0,
          contentTotalChars: 0,
          contentNextOffset: null,
          extras: {},
        }),
      ),
    );
    renderRoutes(ROUTES, '/library/11');
    expect(await screen.findByText('拍摄于 2026-12-01 10:00')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /相册：杭州出差/ })).toHaveAttribute(
      'href',
      '/library/albums/7',
    );
  });
});
