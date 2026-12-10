import {
  ADVANCE_PRESETS,
  MAX_ADVANCE,
  describeDuration,
  durationMinutes,
} from '../lib/advance-options';

export interface AdvancePickerProps {
  value: string[];
  onChange: (value: string[]) => void;
}

/** 提前提醒：多选常用的提前量；已有的非常用值也列出来，保存时原样保留。 */
export function AdvancePicker({ value, onChange }: AdvancePickerProps) {
  const selected = new Set(value.map((item) => durationMinutes(item)));
  const extra = value.filter(
    (item) => !ADVANCE_PRESETS.some((preset) => durationMinutes(preset) === durationMinutes(item)),
  );
  const options = [...ADVANCE_PRESETS, ...extra];
  const full = value.length >= MAX_ADVANCE;

  const toggle = (option: string, checked: boolean): void => {
    const minutes = durationMinutes(option);
    onChange(
      checked ? [...value, option] : value.filter((item) => durationMinutes(item) !== minutes),
    );
  };

  return (
    <fieldset className="flex flex-col gap-1">
      <legend className="text-sm text-muted">提前提醒</legend>
      <div className="flex flex-wrap gap-2">
        {options.map((option) => {
          const checked = selected.has(durationMinutes(option));
          return (
            <label
              key={option}
              className="flex min-h-touch items-center gap-2 rounded-sm border border-border bg-surface px-3"
            >
              <input
                type="checkbox"
                checked={checked}
                disabled={!checked && full}
                onChange={(event) => toggle(option, event.target.checked)}
              />
              <span className="text-sm">提前 {describeDuration(option)}</span>
            </label>
          );
        })}
      </div>
      <span className="text-xs text-muted">
        到点前再提醒一次，正式那次照常提醒；最多 {MAX_ADVANCE} 个。
      </span>
    </fieldset>
  );
}
