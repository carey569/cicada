import { describeRepeat } from '../lib/rrule-options';
import type { RepeatOption } from '../model';

export interface RepeatPickerProps {
  value: RepeatOption;
  customRrule: string;
  /** 用来描述「每周几」「每月几号」 */
  date: Date | undefined;
  timeZone: string;
  /** 自定义规则的中文描述（编辑已有提醒、规则没改时显示） */
  customHint?: string | undefined;
  error?: string | undefined;
  onChange: (value: RepeatOption) => void;
  onCustomChange: (value: string) => void;
}

const OPTIONS: readonly RepeatOption[] = [
  'none',
  'daily',
  'weekdays',
  'weekly',
  'monthly',
  'yearly',
  'lunarMonthly',
  'lunarYearly',
  'custom',
];

function isRepeatOption(value: string): value is RepeatOption {
  return OPTIONS.some((option) => option === value);
}

/** 重复规则：不重复 / 每天 / 工作日 / 每周 / 每月 / 每年 / 农历每月 / 农历每年 / 自定义 RRULE。 */
export function RepeatPicker({
  value,
  customRrule,
  date,
  timeZone,
  customHint,
  error,
  onChange,
  onCustomChange,
}: RepeatPickerProps) {
  return (
    <div className="flex flex-col gap-1">
      <label className="flex flex-col gap-1">
        <span className="text-sm text-muted">重复</span>
        <select
          value={value}
          onChange={(event) => {
            if (isRepeatOption(event.target.value)) onChange(event.target.value);
          }}
          aria-invalid={error !== undefined && value !== 'custom'}
          aria-describedby={error === undefined ? undefined : 'repeat-error'}
          className="min-h-touch rounded-sm border border-border bg-surface px-3"
        >
          {OPTIONS.map((option) => (
            <option key={option} value={option}>
              {describeRepeat(option, date, timeZone)}
            </option>
          ))}
        </select>
      </label>
      {value === 'custom' && (
        <label className="flex flex-col gap-1">
          <span className="text-sm text-muted">RRULE（高级）</span>
          <input
            value={customRrule}
            onChange={(event) => onCustomChange(event.target.value)}
            placeholder="例如 FREQ=WEEKLY;BYDAY=MO,WE"
            autoCapitalize="characters"
            spellCheck={false}
            aria-invalid={error !== undefined}
            aria-describedby={error === undefined ? undefined : 'repeat-error'}
            className="min-h-touch rounded-sm border border-border bg-surface px-3 font-mono"
          />
        </label>
      )}
      {value === 'custom' && customHint !== undefined && (
        <p className="text-sm text-muted">{customHint}</p>
      )}
      {error !== undefined && (
        <p id="repeat-error" role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
