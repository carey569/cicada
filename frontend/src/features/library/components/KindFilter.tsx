import { RECORD_KIND_LABELS, RECORD_KINDS, type RecordKind } from '../model';

export interface KindFilterProps {
  value: RecordKind | undefined;
  onChange: (kind: RecordKind | undefined) => void;
}

/** 类型筛选：全部 / 文字 / 语音 / 链接 / 图片 / 文件。 */
export function KindFilter({ value, onChange }: KindFilterProps) {
  const options: Array<{ key: string; kind: RecordKind | undefined; label: string }> = [
    { key: 'all', kind: undefined, label: '全部' },
    ...RECORD_KINDS.map((kind) => ({ key: kind, kind, label: RECORD_KIND_LABELS[kind] })),
  ];
  return (
    <div role="group" aria-label="按类型筛选" className="flex gap-2 overflow-x-auto pb-1">
      {options.map((option) => {
        const active = option.kind === value;
        return (
          <button
            key={option.key}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(option.kind)}
            className={`min-h-9 shrink-0 rounded-full px-3 text-sm ${active ? 'bg-primary text-on-primary' : 'bg-surface-2 text-fg'}`}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
