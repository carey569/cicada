import { useCallback, useEffect, useRef, useState } from 'react';
import { setBusy } from '../../../shared/lib/busy';
import { showToast } from '../../../shared/lib/toast';
import { extensionForMime, pickRecorderFormat } from '../lib/recorder-mime';

export type RecorderState =
  | { status: 'idle' }
  | { status: 'requesting' } // 正在请求麦克风权限
  | { status: 'recording'; startedAt: number }
  | { status: 'denied' } // 用户拒绝了麦克风权限
  | { status: 'error'; message: string };

export interface RecordingResult {
  blob: Blob;
  mimeType: string;
  extension: string;
  durationMs: number;
}

export interface UseRecorder {
  state: RecorderState;
  elapsedMs: number;
  start(): Promise<void>;
  /** 返回录音；时长不足 1 秒时返回 undefined（视为误触） */
  stop(): Promise<RecordingResult | undefined>;
  cancel(): void;
}

export interface UseRecorderOptions {
  /** 到达 20 分钟、页面切到后台或组件卸载时自动停止并交给它保存 */
  onAutoStop: (result: RecordingResult) => void;
}

export const MAX_RECORDING_MS = 20 * 60 * 1000;
const WARN_AT_MS = 19 * 60 * 1000;
const MIN_RECORDING_MS = 1000;
const TICK_MS = 250;

interface ActiveRecording {
  recorder: MediaRecorder;
  stream: MediaStream;
  chunks: Blob[];
  startedAt: number;
  fallbackMime: string;
  warned: boolean;
}

/** 录音（MediaRecorder）。getUserMedia 只在用户手势里调用（iOS 要求）。 */
export function useRecorder({ onAutoStop }: UseRecorderOptions): UseRecorder {
  const [state, setState] = useState<RecorderState>({ status: 'idle' });
  const [elapsedMs, setElapsedMs] = useState(0);
  const activeRef = useRef<ActiveRecording | undefined>(undefined);
  const onAutoStopRef = useRef(onAutoStop);

  useEffect(() => {
    onAutoStopRef.current = onAutoStop;
  }, [onAutoStop]);

  const release = useCallback((active: ActiveRecording) => {
    // 释放麦克风，否则 iOS 状态栏一直显示录音标记
    for (const track of active.stream.getTracks()) track.stop();
    if (activeRef.current === active) activeRef.current = undefined;
    setBusy('recording', false);
    setElapsedMs(0);
    setState({ status: 'idle' });
  }, []);

  const stop = useCallback((): Promise<RecordingResult | undefined> => {
    const active = activeRef.current;
    if (!active) return Promise.resolve(undefined);
    activeRef.current = undefined;
    return new Promise((resolve) => {
      const finish = (): void => {
        const durationMs = Date.now() - active.startedAt;
        const mimeType =
          active.recorder.mimeType === '' ? active.fallbackMime : active.recorder.mimeType;
        release(active);
        if (durationMs < MIN_RECORDING_MS || active.chunks.length === 0) {
          resolve(undefined);
          return;
        }
        resolve({
          blob: new Blob(active.chunks, { type: mimeType }),
          mimeType,
          extension: extensionForMime(mimeType),
          durationMs,
        });
      };
      if (active.recorder.state === 'inactive') {
        finish();
      } else {
        active.recorder.onstop = finish;
        active.recorder.stop();
      }
    });
  }, [release]);

  const cancel = useCallback((): void => {
    const active = activeRef.current;
    if (!active) return;
    activeRef.current = undefined;
    active.recorder.onstop = () => release(active);
    if (active.recorder.state === 'inactive') release(active);
    else active.recorder.stop();
  }, [release]);

  const autoStop = useCallback(() => {
    void stop().then((result) => {
      if (result) onAutoStopRef.current(result);
    });
  }, [stop]);

  const start = useCallback(async (): Promise<void> => {
    if (activeRef.current) return;
    if (
      typeof MediaRecorder === 'undefined' ||
      typeof navigator.mediaDevices?.getUserMedia !== 'function'
    ) {
      setState({ status: 'error', message: '当前浏览器不支持录音' });
      return;
    }
    setState({ status: 'requesting' });
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
      });
    } catch (err) {
      const name = err instanceof DOMException ? err.name : '';
      if (name === 'NotAllowedError' || name === 'SecurityError') setState({ status: 'denied' });
      else if (name === 'NotFoundError') setState({ status: 'error', message: '没有找到麦克风' });
      else setState({ status: 'error', message: '无法开始录音' });
      return;
    }
    const format = pickRecorderFormat((type) => MediaRecorder.isTypeSupported(type));
    const recorder =
      format.mimeType === undefined
        ? new MediaRecorder(stream)
        : new MediaRecorder(stream, { mimeType: format.mimeType });
    const active: ActiveRecording = {
      recorder,
      stream,
      chunks: [],
      startedAt: Date.now(),
      fallbackMime: format.mimeType ?? 'audio/webm',
      warned: false,
    };
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) active.chunks.push(event.data);
    };
    activeRef.current = active;
    // 每秒产出一个数据块，存在内存数组里，stop() 时合并
    recorder.start(1000);
    setBusy('recording', true);
    setElapsedMs(0);
    setState({ status: 'recording', startedAt: active.startedAt });
  }, []);

  // 计时、19 分钟提醒、20 分钟自动停止
  useEffect(() => {
    if (state.status !== 'recording') return undefined;
    const timer = setInterval(() => {
      const active = activeRef.current;
      if (!active) return;
      const elapsed = Date.now() - active.startedAt;
      setElapsedMs(elapsed);
      if (elapsed >= MAX_RECORDING_MS) {
        showToast('录音已到 20 分钟，已自动保存');
        autoStop();
      } else if (elapsed >= WARN_AT_MS && !active.warned) {
        active.warned = true;
        showToast('还剩 1 分钟');
      }
    }, TICK_MS);
    return () => clearInterval(timer);
  }, [state.status, autoStop]);

  // 页面切到后台时停止并保存：iOS 切到后台后录音会被系统打断
  useEffect(() => {
    const onVisibility = (): void => {
      if (document.visibilityState === 'hidden' && activeRef.current) autoStop();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, [autoStop]);

  // 组件卸载时停止并保存已录内容
  useEffect(() => () => autoStop(), [autoStop]);

  return { state, elapsedMs, start, stop, cancel };
}
