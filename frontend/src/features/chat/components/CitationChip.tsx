import { Link } from 'react-router';
import { recordPath } from '../../library';
import type { Citation } from '../model';

export interface CitationChipProps {
  recordId: string;
  citation: Citation | undefined;
}

/** 回答正文里的引用 #123：点击进入记录详情；悬停或长按时显示标题和片段。 */
export function CitationChip({ recordId, citation }: CitationChipProps) {
  const hint = citation ? `${citation.title}：${citation.snippet}` : undefined;
  return (
    <Link
      to={recordPath(recordId)}
      title={hint}
      aria-label={citation ? `引用记录 #${recordId}：${citation.title}` : `引用记录 #${recordId}`}
      className="mx-0.5 inline-block rounded-sm bg-primary-soft px-1 text-sm font-medium text-primary no-underline"
    >
      #{recordId}
    </Link>
  );
}
