import { useState } from 'react';
import { fromDateTimeLocalValue, toDateTimeLocalValue } from '../../../shared/lib/format-date';
import { BottomSheet } from '../../../shared/ui/BottomSheet';
import { Button } from '../../../shared/ui/Button';
import type { SnoozeChoice, SnoozePreset } from '../model';

export interface SnoozeSheetProps {
  open: boolean;
  timeZone: string;
  isBusy: boolean;
  onSelect: (choice: SnoozeChoice) => void;
  onClose: () => void;
}

const PRESETS: ReadonlyArray<{ option: SnoozePreset; label: string }> = [
  { option: '10m', label: '10 分钟后' },
  { option: '1h', label: '1 小时后' },
  { option: 'tonight', label: '今晚 20:00' },
  { option: 'tomorrow-morning', label: '明天 9:00' },
];

const HOUR_MS = 60 * 60 * 1000;

/** 推迟面板：10 分钟后 / 1 小时后 / 今晚 / 明天 9:00 / 选择时间。 */
export function SnoozeSheet({ open, timeZone, isBusy, onSelect, onClose }: SnoozeSheetProps) {
  const [custom, setCustom] = useState(false);
  const [value, setValue] = useState('');
  const [error, setError] = useState<string | undefined>(undefined);

  const handleClose = (): void => {
    setCustom(false);
    setError(undefined);
    onClose();
  };

  const handleCustom = (): void => {
    const iso = fromDateTimeLocalValue(value, timeZone);
    if (iso === undefined) {
      setError('请选择时间');
      return;
    }
    const until = new Date(iso);
    if (until.getTime() <= Date.now() + 30_000) {
      setError('这个时间已经过了');
      return;
    }
    onSelect({ option: 'custom', until });
  };

  return (
    <BottomSheet open={open} title="推迟到" onClose={handleClose}>
      {custom ? (
        <div className="flex flex-col gap-3">
          <label className="flex flex-col gap-1">
            <span className="text-sm text-muted">选择时间</span>
            <input
              type="datetime-local"
              value={value}
              onChange={(event) => {
                setValue(event.target.value);
                setError(undefined);
              }}
              aria-invalid={error !== undefined}
              aria-describedby={error === undefined ? undefined : 'snooze-error'}
              className="min-h-touch rounded-sm border border-border bg-surface px-3"
            />
          </label>
          {error !== undefined && (
            <p id="snooze-error" role="alert" className="text-sm text-danger">
              {error}
            </p>
          )}
          <div className="flex gap-2">
            <Button variant="primary" onClick={handleCustom} disabled={isBusy}>
              确定
            </Button>
            <Button variant="ghost" onClick={() => setCustom(false)}>
              返回
            </Button>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {PRESETS.map((preset) => (
            <Button
              key={preset.option}
              size="lg"
              disabled={isBusy}
              onClick={() => onSelect({ option: preset.option })}
            >
              {preset.label}
            </Button>
          ))}
          <Button
            size="lg"
            variant="ghost"
            onClick={() => {
              setValue(toDateTimeLocalValue(new Date(Date.now() + HOUR_MS), timeZone));
              setCustom(true);
            }}
          >
            选择时间…
          </Button>
        </div>
      )}
    </BottomSheet>
  );
}
