import { currentMonth, formatMonthLabel } from '../../../shared/lib/format-date';
import { formatCny, formatHours, formatPercent } from '../../../shared/lib/format-number';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { useUsageStats } from '../hooks/useUsageStats';

/** 本月用量：模型费用、缓存命中率、语音转写，以及当前模型配置的状态。 */
export function UsageSummary() {
  const month = currentMonth();
  const query = useUsageStats(month);

  return (
    <section aria-labelledby="usage-heading" className="flex flex-col gap-2">
      <h2 id="usage-heading" className="text-sm font-semibold text-muted">
        本月用量（{formatMonthLabel(month)}）
      </h2>
      {query.isPending ? (
        <Skeleton rows={1} />
      ) : query.error !== null ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <>
          <p>
            模型费用 {formatCny(query.data.totalCost)}
            {query.data.cacheHitRate !== undefined &&
              ` · 缓存命中 ${formatPercent(query.data.cacheHitRate)}`}
          </p>
          {query.data.asr && (
            <p>
              语音转写 {formatHours(query.data.asr.seconds)} · {formatCny(query.data.asr.cost)}
            </p>
          )}
          {query.data.models.length > 0 && (
            <ul className="flex flex-col gap-0.5 text-sm text-muted">
              {query.data.models.map((model) => (
                <li key={model.role} className={model.ok ? '' : 'text-warning'}>
                  {model.role}：{model.provider} / {model.model}
                  {!model.ok && `（${model.status}，配置的模型可能已下线）`}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
