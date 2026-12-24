import { useState } from 'react';
import { Link } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { Button } from '../../../shared/ui/Button';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Loading } from '../../../shared/ui/Loading';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { useProfile, useProfileMutations, useProfileVersions } from '../hooks/useEvolutionData';
import type { ProfileSectionKey } from '../model';

/** 我 › 画像：8 节画像展示、手动编辑并锁定、解锁、历史版本差异与立即重建。 */
export function ProfilePage() {
  const profile = useProfile();
  const mutations = useProfileMutations();
  const [editingKey, setEditingKey] = useState<ProfileSectionKey | undefined>(undefined);
  const [draftBody, setDraftBody] = useState('');
  const [showVersions, setShowVersions] = useState(false);
  const versions = useProfileVersions(showVersions);

  const startEdit = (key: ProfileSectionKey, body: string) => {
    setEditingKey(key);
    setDraftBody(body === '（暂无）' ? '' : body);
  };

  const saveEdit = () => {
    if (editingKey === undefined || !profile.data) return;
    mutations.editSection.mutate(
      { key: editingKey, body: draftBody, baseVersion: profile.data.version },
      { onSuccess: () => setEditingKey(undefined) },
    );
  };

  return (
    <>
      <PageHeader
        title="我的画像"
        left={
          <Link to="/settings" className="px-2 py-1 text-sm text-primary">
            返回
          </Link>
        }
        right={
          <Button
            size="sm"
            variant="ghost"
            onClick={() => mutations.rebuild.mutate()}
            disabled={mutations.rebuild.isPending}
          >
            {mutations.rebuild.isPending ? '重建中…' : '重建'}
          </Button>
        }
      />

      <div className="mx-auto flex max-w-content flex-col gap-4 px-4 py-4">
        {profile.isLoading && <Loading />}
        {profile.isError && (
          <ErrorState error={profile.error} onRetry={() => void profile.refetch()} />
        )}

        {profile.data && (
          <>
            <div className="flex items-center justify-between rounded-xl border border-border bg-surface px-4 py-3 text-xs text-muted">
              <span>
                版本 v{profile.data.version} · {profile.data.reason}
              </span>
              <button
                type="button"
                onClick={() => setShowVersions((v) => !v)}
                className="font-medium text-primary"
              >
                {showVersions ? '隐藏历史' : '版本历史'}
              </button>
            </div>

            {mutations.editSection.isError && (
              <p className="rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger">
                {toUserMessage(mutations.editSection.error)}
              </p>
            )}

            {showVersions && (
              <div className="flex flex-col gap-2 rounded-xl border border-border bg-surface p-3">
                <h2 className="text-sm font-semibold">历史版本</h2>
                {versions.isLoading && <p className="text-xs text-muted">加载中…</p>}
                {versions.data && versions.data.items.length === 0 && (
                  <p className="text-xs text-muted">暂无历史版本</p>
                )}
                {versions.data?.items.map((ver) => (
                  <div key={ver.id} className="border-t border-border pt-2 text-xs">
                    <div className="flex justify-between font-medium">
                      <span>
                        v{ver.version} · {ver.reason}
                      </span>
                      <span className="text-muted">{ver.createdAt.toLocaleString()}</span>
                    </div>
                    {ver.diffMd && (
                      <pre className="mt-1 overflow-x-auto whitespace-pre-wrap rounded bg-surface-2 p-2 text-[11px] text-muted">
                        {ver.diffMd}
                      </pre>
                    )}
                  </div>
                ))}
              </div>
            )}

            {profile.data.sections.map((section) => {
              const isEditing = editingKey === section.key;
              return (
                <section
                  key={section.key}
                  className="flex flex-col gap-2 rounded-xl border border-border bg-surface p-4"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <h2 className="text-sm font-semibold">{section.title}</h2>
                      {section.locked && (
                        <span className="rounded bg-primary/15 px-1.5 py-0.5 text-[11px] text-primary">
                          已锁定
                        </span>
                      )}
                    </div>
                    <div className="flex gap-1.5">
                      {section.locked && !isEditing && (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => mutations.unlockSection.mutate(section.key)}
                          disabled={mutations.unlockSection.isPending}
                        >
                          解锁
                        </Button>
                      )}
                      {!isEditing && (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => startEdit(section.key, section.body)}
                        >
                          编辑
                        </Button>
                      )}
                    </div>
                  </div>

                  {isEditing ? (
                    <div className="flex flex-col gap-2">
                      <textarea
                        value={draftBody}
                        onChange={(e) => setDraftBody(e.target.value)}
                        rows={4}
                        placeholder="用「- 」开头的要点列表，编辑后将自动锁定该节"
                        className="w-full rounded-lg border border-border bg-bg p-2.5 text-sm text-fg outline-none focus:border-primary"
                      />
                      <div className="flex justify-end gap-2">
                        <Button size="sm" variant="ghost" onClick={() => setEditingKey(undefined)}>
                          取消
                        </Button>
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={saveEdit}
                          disabled={mutations.editSection.isPending}
                        >
                          保存并锁定
                        </Button>
                      </div>
                    </div>
                  ) : section.items.length === 0 ? (
                    <p className="text-sm text-muted">（暂无）</p>
                  ) : (
                    <ul className="flex list-disc flex-col gap-1.5 pl-4 text-sm">
                      {section.items.map((item, idx) => (
                        <li key={`${section.key}-${idx}`}>
                          <span>{item.text}</span>
                          {item.memoryIds.length > 0 && (
                            <span className="ml-1.5 text-xs text-muted">
                              （依据记忆 #{item.memoryIds.join('、#')}）
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              );
            })}
          </>
        )}
      </div>
    </>
  );
}
