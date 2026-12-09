import { Button } from '../../../shared/ui/Button';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { useCaptureTimeline } from '../hooks/useCaptureTimeline';
import { useOfflineQueue } from '../hooks/useOfflineQueue';
import { useRetryRecord } from '../hooks/useRetryRecord';
import { PendingUploadItem } from './PendingUploadItem';
import { TimelineItem } from './TimelineItem';

/** 最近记录时间线：本机待上传的条目在最上面，下面按天分组。 */
export function CaptureTimeline() {
  const timeline = useCaptureTimeline();
  const queue = useOfflineQueue();
  const retry = useRetryRecord();
  // 按记录时间倒序，和服务端条目一致
  const pending = [...queue.items].reverse();

  let serverPart;
  if (timeline.isPending) {
    serverPart = <Skeleton rows={4} label="正在加载最近的记录" />;
  } else if (timeline.error !== null) {
    serverPart = <ErrorState error={timeline.error} onRetry={timeline.refetch} />;
  } else if (timeline.isEmpty && pending.length === 0) {
    serverPart = <Empty message="还没有记录。写点什么，或者点「点击录音」说几句。" />;
  } else {
    serverPart = (
      <>
        {timeline.days.map((day) => (
          <section key={day.key} aria-label={day.label}>
            <h2 className="bg-bg px-4 pt-3 pb-1 text-sm font-semibold text-muted">{day.label}</h2>
            <ul>
              {day.entries.map((entry) => (
                <TimelineItem
                  key={entry.id}
                  entry={entry}
                  isRetrying={retry.isPending && retry.variables === entry.id}
                  onRetry={(id) => retry.mutate(id)}
                />
              ))}
            </ul>
          </section>
        ))}
        {timeline.hasNextPage && (
          <div className="flex justify-center p-4">
            <Button onClick={timeline.fetchNextPage} disabled={timeline.isFetchingNextPage}>
              {timeline.isFetchingNextPage ? '加载中…' : '加载更多'}
            </Button>
          </div>
        )}
      </>
    );
  }

  return (
    <div>
      {pending.length > 0 && (
        <section aria-label="本机待上传">
          <h2 className="bg-bg px-4 pt-3 pb-1 text-sm font-semibold text-muted">本机待上传</h2>
          <ul>
            {pending.map((item) => (
              <PendingUploadItem
                key={item.localId}
                item={item}
                progress={queue.progress[item.localId]}
                onRetry={queue.retry}
                onRemove={queue.remove}
              />
            ))}
          </ul>
        </section>
      )}
      {serverPart}
    </div>
  );
}
