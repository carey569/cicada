import { Link } from 'react-router';
import { formatShortDate } from '../../../shared/lib/format-date';
import { Icon } from '../../../shared/ui/Icon';
import {
  RECORD_KIND_ICONS,
  RECORD_KIND_LABELS,
  RECORD_STATUS_LABELS,
  isProcessing,
  recordPath,
  type RecordItem,
} from '../model';
import { HighlightedText } from './HighlightedText';

export interface RecordListItemProps {
  record: RecordItem;
  onTagClick: (tag: string) => void;
}

/** 库列表的一行：类型图标、标题、日期、命中片段或摘要、标签。 */
export function RecordListItem({ record, onTagClick }: RecordListItemProps) {
  const showStatus = record.status !== 'ready';
  return (
    <li className="border-b border-border px-4 py-3">
      <Link to={recordPath(record.id)} className="block">
        <div className="flex items-center gap-2">
          <Icon name={RECORD_KIND_ICONS[record.kind]} className="size-5 shrink-0 text-muted" />
          <span className="sr-only">{RECORD_KIND_LABELS[record.kind]}</span>
          <span className="min-w-0 flex-1 truncate font-medium">{record.title}</span>
          <time dateTime={record.capturedAt.toISOString()} className="shrink-0 text-xs text-muted">
            {formatShortDate(record.capturedAt)}
          </time>
        </div>
        {record.match ? (
          <p className="mt-1 line-clamp-2 text-sm text-muted">
            <HighlightedText text={record.match.snippet} highlights={record.match.highlights} />
          </p>
        ) : (
          record.summary !== undefined && (
            <p className="mt-1 line-clamp-2 text-sm text-muted">{record.summary}</p>
          )
        )}
        {showStatus && (
          <p
            className={`mt-1 text-xs ${record.status === 'failed' ? 'text-danger' : 'text-muted'}`}
          >
            {isProcessing(record.status) ? '处理中…' : RECORD_STATUS_LABELS[record.status]}
          </p>
        )}
      </Link>
      {record.tags.length > 0 && (
        <div className="mt-1 flex flex-wrap gap-1">
          {record.tags.map((tag) => (
            <button
              key={tag}
              type="button"
              onClick={() => onTagClick(tag)}
              className="min-h-7 rounded-full px-1.5 text-xs text-primary"
              aria-label={`按标签 ${tag} 筛选`}
            >
              #{tag}
            </button>
          ))}
        </div>
      )}
    </li>
  );
}
