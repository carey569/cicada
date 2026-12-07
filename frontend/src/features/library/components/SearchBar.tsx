import { Icon } from '../../../shared/ui/Icon';

export interface SearchBarProps {
  value: string;
  onChange: (value: string) => void;
}

/** 搜索框（防抖由 useSearchText 处理）。 */
export function SearchBar({ value, onChange }: SearchBarProps) {
  return (
    <label className="flex min-h-touch items-center gap-2 rounded-md border border-border bg-surface px-3">
      <Icon name="search" className="size-5 text-muted" />
      <span className="sr-only">搜索记录</span>
      <input
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder="搜索记录…"
        enterKeyHint="search"
        className="min-w-0 flex-1 bg-transparent py-2 outline-none"
      />
    </label>
  );
}
