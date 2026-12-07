import { Icon } from '../../../shared/ui/Icon';
import type { ToolStatus } from '../model';

export interface ToolStatusLineProps {
  tool: ToolStatus;
}

/** 工具状态：「🔍 正在检索记录：跑步」，结束后变成 ✓ 或 ✕。 */
export function ToolStatusLine({ tool }: ToolStatusLineProps) {
  let status;
  if (tool.ok === undefined) {
    status = (
      <span
        aria-label="进行中"
        className="size-3 animate-spin rounded-full border-2 border-border border-t-primary"
      />
    );
  } else if (tool.ok) {
    status = (
      <span aria-label="完成" className="text-primary">
        <Icon name="check" className="size-4" />
      </span>
    );
  } else {
    status = (
      <span aria-label="失败" className="text-danger">
        <Icon name="close" className="size-4" />
      </span>
    );
  }
  return (
    <p className="flex items-center gap-1.5 text-sm text-muted">
      <Icon name="tool" className="size-4" />
      <span>{tool.label}</span>
      {status}
    </p>
  );
}
