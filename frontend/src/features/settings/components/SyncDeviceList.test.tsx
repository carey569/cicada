import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { SyncDeviceList } from './SyncDeviceList';

describe('SyncDeviceList', () => {
  it('列出设备、权限和同步状态，确认后才撤销', async () => {
    const onRevoke = vi.fn();
    render(
      <SyncDeviceList
        devices={[
          {
            id: '1',
            name: 'Carey 的 iPhone',
            access: 'full',
            createdAt: new Date('2026-12-14T02:00:00Z'),
            lastUsedAt: new Date('2026-12-14T03:00:00Z'),
            photoSyncEnabled: false,
            lastSyncedAt: undefined,
            idleDays: undefined,
          },
          {
            id: '2',
            name: '旧 iPad',
            access: 'photoSyncOnly',
            createdAt: new Date('2026-12-13T02:00:00Z'),
            lastUsedAt: undefined,
            photoSyncEnabled: true,
            lastSyncedAt: undefined,
            idleDays: 4,
          },
        ]}
        isRevoking={false}
        onRevoke={onRevoke}
      />,
    );
    expect(screen.getByText('Carey 的 iPhone')).toBeInTheDocument();
    expect(screen.getByText('App')).toBeInTheDocument();
    expect(screen.getByText('仅相册同步')).toBeInTheDocument();
    expect(screen.getByText(/最近使用/)).toBeInTheDocument();
    expect(screen.getByText('没开自动同步')).toBeInTheDocument();
    expect(screen.getByText('自动同步开着，还没有同步过')).toBeInTheDocument();
    expect(screen.getAllByText(/已经 4 天没有同步/)).toHaveLength(1);

    await userEvent.click(screen.getByRole('button', { name: '撤销 旧 iPad' }));
    const dialog = screen.getByRole('alertdialog', { name: '撤销「旧 iPad」？' });
    expect(onRevoke).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole('button', { name: '撤销' }));
    expect(onRevoke).toHaveBeenCalledWith('2');
  });

  it('没有设备时说明怎么开始', () => {
    render(<SyncDeviceList devices={[]} isRevoking={false} onRevoke={vi.fn()} />);
    expect(screen.getByText(/还没有登录过的 iPhone App/)).toBeInTheDocument();
  });
});
