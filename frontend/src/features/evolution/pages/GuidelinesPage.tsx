import { useState } from 'react';
import { Link } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { Button } from '../../../shared/ui/Button';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Loading } from '../../../shared/ui/Loading';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { useGuidelineMutations, useGuidelines } from '../hooks/useEvolutionData';
import { GUIDELINE_SCOPE_LABELS, type GuidelineScope } from '../model';

const SCOPES: GuidelineScope[] = ['global', 'chat', 'capture', 'reminder', 'reflection'];

/** 我 › 准则：查看、新增、启用 / 停用行为准则。 */
export function GuidelinesPage() {
  const query = useGuidelines();
  const mutations = useGuidelineMutations();
  const [content, setContent] = useState('');
  const [scope, setScope] = useState<GuidelineScope>('chat');

  const handleAdd = () => {
    if (!content.trim()) return;
    mutations.create.mutate(
      { scope, content: content.trim() },
      { onSuccess: () => setContent('') },
    );
  };

  return (
    <>
      <PageHeader
        title="行为准则"
        left={
          <Link to="/settings" className="px-2 py-1 text-sm text-primary">
            返回
          </Link>
        }
      />

      <div className="mx-auto flex max-w-content flex-col gap-4 px-4 py-4">
        <div className="flex flex-col gap-3 rounded-xl border border-border bg-surface p-4">
          <h2 className="text-sm font-semibold">新增一条准则</h2>
          <input
            type="text"
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder="例如：回答先给结论，再给依据"
            className="w-full rounded-lg border border-border bg-bg px-3 py-2 text-sm text-fg outline-none focus:border-primary"
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-1.5">
              {SCOPES.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setScope(s)}
                  className={`rounded-full px-2.5 py-1 text-xs ${
                    scope === s ? 'bg-primary text-on-primary' : 'bg-surface-2 text-muted'
                  }`}
                >
                  {GUIDELINE_SCOPE_LABELS[s]}
                </button>
              ))}
            </div>
            <Button
              size="sm"
              variant="primary"
              onClick={handleAdd}
              disabled={mutations.create.isPending || !content.trim()}
            >
              添加
            </Button>
          </div>
          {mutations.create.isError && (
            <p className="text-xs text-danger">{toUserMessage(mutations.create.error)}</p>
          )}
        </div>

        {query.isLoading && <Loading />}
        {query.isError && <ErrorState error={query.error} onRetry={() => void query.refetch()} />}
        {query.data && query.data.length === 0 && (
          <Empty message="还没有行为准则，在对话里说「以后回答简短一点」或在上方添加。" />
        )}

        <div className="flex flex-col gap-3">
          {query.data?.map((g) => (
            <article
              key={g.id}
              className="flex flex-col gap-2 rounded-xl border border-border bg-surface p-4"
            >
              <div className="flex items-start justify-between gap-2">
                <p className="text-sm font-medium">{g.content}</p>
                <span
                  className={`shrink-0 rounded px-1.5 py-0.5 text-[11px] ${
                    g.status === 'active' ? 'bg-primary/15 text-primary' : 'bg-surface-2 text-muted'
                  }`}
                >
                  {g.status === 'active' ? '生效中' : g.status === 'proposed' ? '待确认' : '已停用'}
                </span>
              </div>
              <div className="flex items-center justify-between text-xs text-muted">
                <span>作用范围：{GUIDELINE_SCOPE_LABELS[g.scope]}</span>
                <div className="flex gap-2">
                  {g.status === 'active' ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => mutations.update.mutate({ id: g.id, status: 'retired' })}
                      disabled={mutations.update.isPending}
                    >
                      停用
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => mutations.update.mutate({ id: g.id, status: 'active' })}
                      disabled={mutations.update.isPending}
                    >
                      启用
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
