import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useRecorder, type RecordingResult } from './useRecorder';

/** 只实现 useRecorder 用到的部分（模拟 iOS Safari：只支持 audio/mp4） */
class FakeMediaRecorder {
  static created = 0;
  static isTypeSupported(type: string): boolean {
    return type === 'audio/mp4';
  }
  state: 'inactive' | 'recording' = 'inactive';
  mimeType = 'audio/mp4';
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  constructor() {
    FakeMediaRecorder.created += 1;
  }
  start(): void {
    this.state = 'recording';
  }
  stop(): void {
    this.ondataavailable?.({ data: new Blob(['audio'], { type: this.mimeType }) });
    this.state = 'inactive';
    this.onstop?.();
  }
}

let now = 0;
let grantPermission: () => void = () => undefined;
const track = { stop: vi.fn() };
const getUserMedia = vi.fn(
  () =>
    new Promise((resolve) => {
      grantPermission = () => resolve({ getTracks: () => [track] });
    }),
);

beforeEach(() => {
  now = 1_000_000;
  vi.spyOn(Date, 'now').mockImplementation(() => now);
  FakeMediaRecorder.created = 0;
  track.stop.mockClear();
  getUserMedia.mockClear();
  vi.stubGlobal('MediaRecorder', FakeMediaRecorder);
  Object.defineProperty(navigator, 'mediaDevices', {
    value: { getUserMedia },
    configurable: true,
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function renderRecorder() {
  return renderHook(() => useRecorder({ onAutoStop: vi.fn() }));
}

describe('useRecorder', () => {
  it.each(['stop', 'cancel'] as const)(
    '等麦克风权限时 %s：权限回来后立即释放麦克风，不开始录音',
    async (action) => {
      const { result } = renderRecorder();
      act(() => void result.current.start());
      expect(result.current.state.status).toBe('requesting');

      await act(async () => {
        if (action === 'stop') expect(await result.current.stop()).toBeUndefined();
        else result.current.cancel();
      });
      expect(result.current.state.status).toBe('idle');

      await act(async () => grantPermission());
      expect(track.stop).toHaveBeenCalled();
      expect(FakeMediaRecorder.created).toBe(0);
      expect(result.current.state.status).toBe('idle');

      // 之后还能正常再录
      act(() => void result.current.start());
      expect(getUserMedia).toHaveBeenCalledTimes(2);
    },
  );

  it('开始、录满 1 秒以上、完成：得到录音并释放麦克风', async () => {
    const { result } = renderRecorder();
    act(() => void result.current.start());
    await act(async () => grantPermission());
    expect(result.current.state.status).toBe('recording');

    now += 3000;
    let recording: RecordingResult | undefined;
    await act(async () => {
      recording = await result.current.stop();
    });
    expect(recording).toMatchObject({ mimeType: 'audio/mp4', extension: 'm4a', durationMs: 3000 });
    expect(track.stop).toHaveBeenCalled();
    expect(result.current.state.status).toBe('idle');
  });

  it('不足 1 秒视为误触，丢弃', async () => {
    const { result } = renderRecorder();
    act(() => void result.current.start());
    await act(async () => grantPermission());
    now += 500;
    await act(async () => {
      expect(await result.current.stop()).toBeUndefined();
    });
    expect(track.stop).toHaveBeenCalled();
  });
});
