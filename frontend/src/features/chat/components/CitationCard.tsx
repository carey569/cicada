import { Link } from 'react-router';
import { formatShortDate } from '../../../shared/lib/format-date';
import { Icon } from '../../../shared/ui/Icon';
import { RECORD_KIND_ICONS, recordPath, type RecordKind } from '../../library';
import type { Citation } from '../model';

export interface CitationCardProps {
  citation: Citation;
}

function isKind(kind: string): kind is RecordKind {
  return kind in RECORD_KIND_ICONS;
}

/** 回答下方的引用记录卡片（同一记录只出现一次）。 */
export function CitationCard({ citation }: CitationCardProps) {
  return (
    <Link
      to={recordPath(citation.recordId)}
      className="flex items-start gap-2 rounded-md border border-border bg-surface px-3 py-2"
    >
      <Icon
        name={isKind(citation.kind) ? RECORD_KIND_ICONS[citation.kind] : 'text'}
        className="mt-0.5 size-4 shrink-0 text-muted"
      />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="truncate text-sm font-medium">{citation.title}</span>
          <span className="shrink-0 text-xs text-muted">{formatShortDate(citation.createdAt)}</span>
        </span>
        <span className="line-clamp-2 text-xs text-muted">{citation.snippet}</span>
      </span>
    </Link>
  );
}
