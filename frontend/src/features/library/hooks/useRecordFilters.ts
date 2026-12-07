import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router';
import { isRecordKind, type RecordFilters, type RecordKind } from '../model';

type FilterKey = keyof RecordFilters;

function nonEmpty(value: string | null): string | undefined {
  return value === null || value.trim() === '' ? undefined : value;
}

export interface UseRecordFilters {
  filters: RecordFilters;
  setQuery: (q: string) => void;
  setKind: (kind: RecordKind | undefined) => void;
  setTag: (tag: string | undefined) => void;
  setRange: (since: string | undefined, until: string | undefined) => void;
  hasFilters: boolean;
}

/** 读写库的筛选条件。条件全部放在 URL 查询参数里，刷新和返回都能保持。 */
export function useRecordFilters(): UseRecordFilters {
  const [params, setParams] = useSearchParams();

  const filters = useMemo<RecordFilters>(() => {
    const kind = params.get('kind');
    return {
      q: nonEmpty(params.get('q')),
      kind: isRecordKind(kind) ? kind : undefined,
      tag: nonEmpty(params.get('tag')),
      since: nonEmpty(params.get('since')),
      until: nonEmpty(params.get('until')),
    };
  }, [params]);

  const update = useCallback(
    (patch: Partial<Record<FilterKey, string | undefined>>) => {
      setParams(
        (previous) => {
          const next = new URLSearchParams(previous);
          for (const [key, value] of Object.entries(patch)) {
            if (value === undefined || value === '') next.delete(key);
            else next.set(key, value);
          }
          return next;
        },
        { replace: true },
      );
    },
    [setParams],
  );

  return {
    filters,
    setQuery: useCallback((q: string) => update({ q }), [update]),
    setKind: useCallback((kind: RecordKind | undefined) => update({ kind }), [update]),
    setTag: useCallback((tag: string | undefined) => update({ tag }), [update]),
    setRange: useCallback(
      (since: string | undefined, until: string | undefined) => update({ since, until }),
      [update],
    ),
    hasFilters:
      filters.q !== undefined ||
      filters.kind !== undefined ||
      filters.tag !== undefined ||
      filters.since !== undefined ||
      filters.until !== undefined,
  };
}
