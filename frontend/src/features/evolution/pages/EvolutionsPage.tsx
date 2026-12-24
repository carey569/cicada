import { useState } from 'react';
import { Link } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { Button } from '../../../shared/ui/Button';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Loading } from '../../../shared/ui/Loading';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { useEvolutionMutations, useEvolutions } from '../hooks/useEvolutionData';
import { EVOLUTION_STATUS_LABELS, type EvolutionImportance } from '../model';

/** 我 › 进化日志：筛选重要/全部、批准或拒绝待确认提议、一键回滚。 */
export function EvolutionsPage() {
  const [importance, setImportance] = useState<EvolutionImportance | undefined>('major');
  const query = useEvolutions({ importance });
  const mutations = useEvolutionMutations();

  return (
    <>
      <PageHeader
        title="进化日志"
        left={
          <Link to="/settings" className="px-2 py-1 text-sm text-primary">
            返回
          </Link>
        }
      />

      <div className="mx-auto flex max-w-content flex-col gap-4 px-4 py-4">
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setImportance('major')}
            className={`rounded-full px-3 py-1 text-xs ${
              importance === 'major' ? 'bg-primary text-on-primary' : 'bg-surface-2 text-muted'
            }`}
          >
            重要变更
          </button>
          <button
            type="button"
            onClick={() => setImportance(undefined)}
            className={`rounded-full px-3 py-1 text-xs ${
              importance === undefined ? 'bg-primary text-on-primary' : 'bg-surface-2 text-muted'
            }`}
          >
            全部日志
          </button>
        </div>

        {(mutations.rollback.isError || mutations.approve.isError || mutations.reject.isError) && (
          <p className="rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger">
            {toUserMessage(
              mutations.rollback.error ?? mutations.approve.error ?? mutations.reject.error,
            )}
          </p>
        )}

        {query.isLoading && <Loading />}
        {query.isError && <ErrorState error={query.error} onRetry={() => void query.refetch()} />}
        {query.data && query.data.items.length === 0 && (
          <Empty message="暂无进化记录，画像更新、准则调整和记忆变更都会记录在这里并支持回滚。" />
        )}

        <div className="flex flex-col gap-3">
          {query.data?.items.map((item) => (
            <article
              key={item.id}
              className="flex flex-col gap-2 rounded-xl border border-border bg-surface p-4"
            >
              <div className="flex items-start justify-between gap-2">
                <p className="text-sm font-medium">{item.summary}</p>
                <span
                  className={`shrink-0 rounded px-1.5 py-0.5 text-[11px] ${
                    item.status === 'proposed'
                      ? 'bg-primary/15 text-primary'
                      : 'bg-surface-2 text-muted'
                  }`}
                >
                  {EVOLUTION_STATUS_LABELS[item.status]}
                </span>
              </div>
              <p className="text-xs text-muted">{item.reason}</p>
              <div className="flex items-center justify-between pt-1 text-xs text-muted">
                <span>{item.createdAt?.toLocaleString() ?? ''}</span>
                <div className="flex gap-2">
                  {item.status === 'proposed' && (
                    <>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => mutations.reject.mutate(item.id)}
                        disabled={mutations.reject.isPending}
                      >
                        拒绝
                      </Button>
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={() => mutations.approve.mutate(item.id)}
                        disabled={mutations.approve.isPending}
                      >
                        批准生效
                      </Button>
                    </>
                  )}
                  {item.rollbackable && (
                    <Button
                      size="sm"
                      variant="danger"
                      onClick={() => mutations.rollback.mutate(item.id)}
                      disabled={mutations.rollback.isPending}
                    >
                      回滚
                    </Button>
                  )}
                </div>
              </div>
            </article>
          ))}
        </div>
      </div>
    </>
  );
}
