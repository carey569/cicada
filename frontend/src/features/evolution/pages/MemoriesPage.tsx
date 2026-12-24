import { useState } from 'react';
import { Link } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { Button } from '../../../shared/ui/Button';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Loading } from '../../../shared/ui/Loading';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { useMemories, useMemoryMutations } from '../hooks/useEvolutionData';
import { MEMORY_KIND_LABELS, PROFILE_SECTION_LABELS, type MemoryKind } from '../model';

const KIND_OPTIONS: MemoryKind[] = [
  'fact',
  'preference',
  'goal',
  'person',
  'habit_pattern',
  'value',
];

/** 我 › 记忆：搜索筛选、手动新增、固定/取消固定、删除。 */
export function MemoriesPage() {
  const [q, setQ] = useState('');
  const [kind, setKind] = useState<MemoryKind | undefined>(undefined);
  const [adding, setAdding] = useState(false);
  const [newContent, setNewContent] = useState('');
  const [newKind, setNewKind] = useState<MemoryKind>('fact');

  const query = useMemories({ q: q.trim() || undefined, kind });
  const mutations = useMemoryMutations();

  const handleCreate = () => {
    if (!newContent.trim()) return;
    mutations.create.mutate(
      { content: newContent.trim(), kind: newKind, pinned: true },
      {
        onSuccess: () => {
          setNewContent('');
          setAdding(false);
        },
      },
    );
  };

  return (
    <>
      <PageHeader
        title="长期记忆"
        left={
          <Link to="/settings" className="px-2 py-1 text-sm text-primary">
            返回
          </Link>
        }
        right={
          <Button size="sm" variant="primary" onClick={() => setAdding((v) => !v)}>
            {adding ? '收起' : '新增'}
          </Button>
        }
      />

      <div className="mx-auto flex max-w-content flex-col gap-4 px-4 py-4">
        {adding && (
          <div className="flex flex-col gap-3 rounded-xl border border-border bg-surface p-4">
            <h2 className="text-sm font-semibold">手动添加一条固定记忆</h2>
            <textarea
              value={newContent}
              onChange={(e) => setNewContent(e.target.value)}
              rows={2}
              placeholder="用一句话描述（如：用户对花生过敏）"
              className="w-full rounded-lg border border-border bg-bg p-2.5 text-sm text-fg outline-none focus:border-primary"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1.5">
                {KIND_OPTIONS.map((k) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setNewKind(k)}
                    className={`rounded-full px-2.5 py-1 text-xs ${
                      newKind === k ? 'bg-primary text-on-primary' : 'bg-surface-2 text-muted'
                    }`}
                  >
                    {MEMORY_KIND_LABELS[k]}
                  </button>
                ))}
              </div>
              <Button
                size="sm"
                variant="primary"
                onClick={handleCreate}
                disabled={mutations.create.isPending || !newContent.trim()}
              >
                保存
              </Button>
            </div>
            {mutations.create.isError && (
              <p className="text-xs text-danger">{toUserMessage(mutations.create.error)}</p>
            )}
          </div>
        )}

        <div className="flex flex-col gap-2">
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="搜索长期记忆…"
            className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-fg outline-none focus:border-primary"
          />
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => setKind(undefined)}
              className={`rounded-full px-2.5 py-1 text-xs ${
                kind === undefined ? 'bg-primary text-on-primary' : 'bg-surface-2 text-muted'
              }`}
            >
              全部
            </button>
            {KIND_OPTIONS.map((k) => (
              <button
                key={k}
                type="button"
                onClick={() => setKind(k)}
                className={`rounded-full px-2.5 py-1 text-xs ${
                  kind === k ? 'bg-primary text-on-primary' : 'bg-surface-2 text-muted'
                }`}
              >
                {MEMORY_KIND_LABELS[k]}
              </button>
            ))}
          </div>
        </div>

        {query.isLoading && <Loading />}
        {query.isError && <ErrorState error={query.error} onRetry={() => void query.refetch()} />}
        {query.data && query.data.items.length === 0 && (
          <Empty message="还没有长期记忆，日常记录和对话会自动沉淀，也可以右上角手动添加。" />
        )}

        <div className="flex flex-col gap-3">
          {query.data?.items.map((mem) => (
            <article
              key={mem.id}
              className="flex flex-col gap-2 rounded-xl border border-border bg-surface p-4"
            >
              <div className="flex items-start justify-between gap-2">
                <p className="text-sm font-medium leading-relaxed">{mem.content}</p>
                {mem.pinned && (
                  <span className="shrink-0 rounded bg-primary/15 px-1.5 py-0.5 text-[11px] text-primary">
                    已固定
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
                <span>{MEMORY_KIND_LABELS[mem.kind]}</span>
                <span>·</span>
                <span>{PROFILE_SECTION_LABELS[mem.section]}</span>
                <span>·</span>
                <span>重要度 {mem.importance}/5</span>
                <span>·</span>
                <span>置信度 {Math.round(mem.confidence * 100)}%</span>
              </div>
              <div className="flex justify-end gap-2 pt-1">
                {!mem.pinned ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => mutations.confirm.mutate(mem.id)}
                    disabled={mutations.confirm.isPending}
                  >
                    确认固定
                  </Button>
                ) : (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => mutations.update.mutate({ id: mem.id, pinned: false })}
                    disabled={mutations.update.isPending}
                  >
                    取消固定
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="danger"
                  onClick={() => mutations.remove.mutate(mem.id)}
                  disabled={mutations.remove.isPending}
                >
                  删除
                </Button>
              </div>
            </article>
          ))}
        </div>
      </div>
    </>
  );
}
