export interface LoadingProps {
  label?: string;
  fullscreen?: boolean;
}

/** 加载中：转圈 + 文字。fullscreen 时占满视口（路由守卫、懒加载页面）。 */
export function Loading({ label = '加载中…', fullscreen = false }: LoadingProps) {
  return (
    <div
      role="status"
      className={`flex items-center justify-center gap-2 p-6 text-muted ${fullscreen ? 'min-h-dvh' : ''}`}
    >
      <span
        aria-hidden="true"
        className="size-5 animate-spin rounded-full border-2 border-border border-t-primary"
      />
      <span>{label}</span>
    </div>
  );
}
