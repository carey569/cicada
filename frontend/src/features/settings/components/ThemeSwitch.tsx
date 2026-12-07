import type { ThemePreference } from '../../../shared/lib/theme';
import { useTheme } from '../hooks/useTheme';

const OPTIONS: ReadonlyArray<{ value: ThemePreference; label: string }> = [
  { value: 'system', label: '跟随系统' },
  { value: 'light', label: '浅色' },
  { value: 'dark', label: '深色' },
];

/** 外观切换：跟随系统 / 浅色 / 深色。 */
export function ThemeSwitch() {
  const [preference, setPreference] = useTheme();
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="mb-2 text-sm font-semibold text-muted">外观</legend>
      <div className="flex rounded-md bg-surface-2 p-1">
        {OPTIONS.map((option) => (
          <label
            key={option.value}
            className={`flex min-h-10 flex-1 cursor-pointer items-center justify-center rounded-sm text-sm ${preference === option.value ? 'bg-surface font-medium shadow-sm' : 'text-muted'}`}
          >
            <input
              type="radio"
              name="theme"
              value={option.value}
              checked={preference === option.value}
              onChange={() => setPreference(option.value)}
              className="sr-only"
            />
            {option.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
