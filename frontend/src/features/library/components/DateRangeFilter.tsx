import { daysAgoDateValue } from '../../../shared/lib/format-date';

export interface DateRangeFilterProps {
  since: string | undefined;
  until: string | undefined;
  onChange: (since: string | undefined, until: string | undefined) => void;
}

type Preset = 'all' | '7d' | '30d' | 'custom';

function emptyToUndefined(value: string): string | undefined {
  return value === '' ? undefined : value;
}

function currentPreset(since: string | undefined, until: string | undefined): Preset {
  if (since === undefined && until === undefined) return 'all';
  if (until === undefined && since === daysAgoDateValue(6)) return '7d';
  if (until === undefined && since === daysAgoDateValue(29)) return '30d';
  return 'custom';
}

/** 时间筛选：不限 / 最近 7 天 / 最近 30 天 / 自定义范围。 */
export function DateRangeFilter({ since, until, onChange }: DateRangeFilterProps) {
  const preset = currentPreset(since, until);

  const handlePreset = (value: string): void => {
    if (value === 'all') onChange(undefined, undefined);
    else if (value === '7d') onChange(daysAgoDateValue(6), undefined);
    else if (value === '30d') onChange(daysAgoDateValue(29), undefined);
    else onChange(since ?? daysAgoDateValue(6), until ?? daysAgoDateValue(0));
  };

  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <label className="flex items-center gap-1">
        <span className="text-muted">时间</span>
        <select
          value={preset}
          onChange={(event) => handlePreset(event.target.value)}
          className="min-h-9 rounded-sm border border-border bg-surface px-2"
        >
          <option value="all">不限</option>
          <option value="7d">最近 7 天</option>
          <option value="30d">最近 30 天</option>
          <option value="custom">自定义</option>
        </select>
      </label>
      {preset === 'custom' && (
        <>
          <label className="flex items-center gap-1">
            <span className="sr-only">开始日期</span>
            <input
              type="date"
              value={since ?? ''}
              onChange={(event) => onChange(emptyToUndefined(event.target.value), until)}
              className="min-h-9 rounded-sm border border-border bg-surface px-2"
            />
          </label>
          <span aria-hidden="true">–</span>
          <label className="flex items-center gap-1">
            <span className="sr-only">结束日期</span>
            <input
              type="date"
              value={until ?? ''}
              onChange={(event) => onChange(since, emptyToUndefined(event.target.value))}
              className="min-h-9 rounded-sm border border-border bg-surface px-2"
            />
          </label>
        </>
      )}
    </div>
  );
}
