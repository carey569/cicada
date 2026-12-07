import { QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import { http } from 'msw';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ok } from '../../../test/envelope';
import { recordDto, recordPage } from '../../../test/fixtures';
import { createTestQueryClient } from '../../../test/render';
import { server } from '../../../test/server';
import type { TimelinePage } from '../model';
import { timelineRefetchInterval, useCaptureTimeline } from './useCaptureTimeline';

function page(statuses: Array<'pending' | 'processing' | 'ready' | 'failed'>) {
  return recordPage(
    statuses.map((status, index) =>
      recordDto({ id: String(index + 1), rawText: `记录 ${index + 1}`, status }),
    ),
  );
}

function timelinePage(statuses: Array<TimelinePage['entries'][number]['status']>): TimelinePage {
  return {
    entries: statuses.map((status, index) => ({
      id: String(index),
      kind: 'text',
      title: 't',
      status,
      capturedAt: new Date(),
      errorCode: undefined,
      errorMessage: undefined,
      warnings: [],
      retryable: false,
      reminders: [],
      suggestions: [],
    })),
    total: statuses.length,
    page: 1,
    pageSize: 20,
  };
}

describe('timelineRefetchInterval', () => {
  it('有 pending / processing 的记录时每 3 秒刷新，没有时不刷新', () => {
    expect(timelineRefetchInterval([timelinePage(['ready', 'processing'])])).toBe(3000);
    expect(timelineRefetchInterval([timelinePage(['ready']), timelinePage(['pending'])])).toBe(
      3000,
    );
    expect(timelineRefetchInterval([timelinePage(['ready', 'failed'])])).toBe(false);
    expect(timelineRefetchInterval(undefined)).toBe(false);
  });
});

describe('useCaptureTimeline', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('记录处理中时每 3 秒刷新一次，全部处理完立即停止', async () => {
    const responses = [page(['processing']), page(['processing']), page(['ready'])];
    let calls = 0;
    server.use(
      http.get('*/api/v1/records', () => {
        const body = responses[Math.min(calls, responses.length - 1)];
        calls += 1;
        return ok(body);
      }),
    );
    const queryClient = createTestQueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useCaptureTimeline(), { wrapper });

    await waitFor(() => expect(result.current.isPending).toBe(false));
    expect(calls).toBe(1);
    expect(result.current.days[0]?.entries[0]?.title).toBe('记录 1');

    await vi.advanceTimersByTimeAsync(3000);
    await waitFor(() => expect(calls).toBe(2));
    await vi.advanceTimersByTimeAsync(3000);
    await waitFor(() => expect(result.current.days[0]?.entries[0]?.status).toBe('ready'));
    expect(calls).toBe(3);

    // 全部处理完：不再发请求
    await vi.advanceTimersByTimeAsync(10_000);
    expect(calls).toBe(3);
  });
});
