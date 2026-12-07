export interface SkeletonProps {
  /** 行数 */
  rows?: number;
  label?: string;
}

/** 骨架屏：列表加载时的占位。 */
export function Skeleton({ rows = 4, label = '加载中…' }: SkeletonProps) {
  const keys = Array.from({ length: rows }, (_, i) => `skeleton-${i}`);
  return (
    <div role="status" aria-label={label} className="flex flex-col gap-3 p-4">
      {keys.map((key) => (
        <div key={key} className="flex animate-pulse flex-col gap-2">
          <div className="h-4 w-2/3 rounded-sm bg-surface-2" />
          <div className="h-3 w-full rounded-sm bg-surface-2" />
        </div>
      ))}
    </div>
  );
}
