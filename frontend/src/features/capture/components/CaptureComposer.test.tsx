import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { RecorderState, UseRecorder } from '../hooks/useRecorder';
import { CaptureComposer } from './CaptureComposer';

function fakeRecorder(state: RecorderState, elapsedMs = 0): UseRecorder {
  return {
    state,
    elapsedMs,
    start: vi.fn(() => Promise.resolve()),
    stop: vi.fn(() => Promise.resolve(undefined)),
    cancel: vi.fn(),
  };
}

function renderComposer(recorder: UseRecorder) {
  const handlers = { onRecordDone: vi.fn(), onRecordCancel: vi.fn() };
  render(
    <CaptureComposer
      text=""
      onTextChange={vi.fn()}
      onSave={vi.fn()}
      recorder={recorder}
      onFilesChosen={vi.fn()}
      {...handlers}
    />,
  );
  return handlers;
}

describe('CaptureComposer 录音', () => {
  it('点一下「点击录音」就开始录音', async () => {
    const start = vi.fn(() => Promise.resolve());
    renderComposer({ ...fakeRecorder({ status: 'idle' }), start });
    await userEvent.click(screen.getByRole('button', { name: '点击录音' }));
    expect(start).toHaveBeenCalledOnce();
  });

  it('等麦克风权限时已经显示录音条：可以取消，「完成」不可点', async () => {
    const handlers = renderComposer(fakeRecorder({ status: 'requesting' }));
    expect(screen.getByText('准备录音…')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '点击录音' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '完成' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: '取消' }));
    expect(handlers.onRecordCancel).toHaveBeenCalledOnce();
  });

  it('录音中显示时长，点「完成」保存', async () => {
    const handlers = renderComposer(fakeRecorder({ status: 'recording', startedAt: 0 }, 42_000));
    expect(screen.getByRole('timer', { name: '录音时长' })).toHaveTextContent('00:42');
    await userEvent.click(screen.getByRole('button', { name: '完成' }));
    expect(handlers.onRecordDone).toHaveBeenCalledOnce();
  });
});
