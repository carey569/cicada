import { Link } from 'react-router';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { Button } from '../../../shared/ui/Button';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Icon } from '../../../shared/ui/Icon';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { DateRangeFilter } from '../components/DateRangeFilter';
import { KindFilter } from '../components/KindFilter';
import { RecordListItem } from '../components/RecordListItem';
import { SearchBar } from '../components/SearchBar';
import { useRecordFilters } from '../hooks/useRecordFilters';
import { useRecordSearch } from '../hooks/useRecordSearch';
import { useSearchText } from '../hooks/useSearchText';

/** 库：全部记录，按类型、标签、时间筛选，关键词 + 语义搜索。 */
export function RecordListPage() {
  const { filters, setQuery, setKind, setTag, setRange, hasFilters } = useRecordFilters();
  const [searchText, setSearchText] = useSearchText(filters.q ?? '', setQuery);
  const search = useRecordSearch(filters);

  let body;
  if (search.isPending) {
    body = <Skeleton rows={6} />;
  } else if (search.error !== null) {
    body = <ErrorState error={search.error} onRetry={search.refetch} />;
  } else if (search.records.length === 0) {
    body = (
      <Empty
        message={
          hasFilters ? '没有找到相关记录，换个说法试试' : '还没有记录。去「记」页写点什么吧。'
        }
      />
    );
  } else {
    body = (
      <>
        {search.degraded.length > 0 && (
          <p className="mx-4 mt-2 rounded-sm bg-warning-soft px-3 py-2 text-sm text-warning">
            部分检索暂时不可用，结果可能不完整
          </p>
        )}
        <ul aria-label="记录列表">
          {search.records.map((record) => (
            <RecordListItem key={record.id} record={record} onTagClick={setTag} />
          ))}
        </ul>
        {search.hasNextPage && (
          <div className="flex justify-center p-4">
            <Button onClick={search.fetchNextPage} disabled={search.isFetchingNextPage}>
              {search.isFetchingNextPage ? '加载中…' : '加载更多'}
            </Button>
          </div>
        )}
      </>
    );
  }

  return (
    <>
      <PageHeader
        title="库"
        right={
          <Link
            to="/library/albums"
            className="flex min-h-touch items-center gap-1 rounded-md px-3 text-sm font-medium hover:bg-surface-2"
          >
            <Icon name="image" className="size-5" />
            相册
          </Link>
        }
      />
      <div className="flex flex-col gap-2 border-b border-border px-4 py-3">
        <SearchBar value={searchText} onChange={setSearchText} />
        <KindFilter value={filters.kind} onChange={setKind} />
        <div className="flex flex-wrap items-center gap-3">
          <DateRangeFilter since={filters.since} until={filters.until} onChange={setRange} />
          {filters.tag !== undefined && (
            <span className="flex items-center gap-1 rounded-full bg-primary-soft pl-2 text-sm text-primary">
              标签：#{filters.tag}
              <button
                type="button"
                onClick={() => setTag(undefined)}
                aria-label="去掉标签筛选"
                className="flex size-8 items-center justify-center"
              >
                <Icon name="close" className="size-4" />
              </button>
            </span>
          )}
        </div>
      </div>
      {body}
    </>
  );
}
