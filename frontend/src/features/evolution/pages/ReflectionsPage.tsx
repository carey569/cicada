import { Link } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { Button } from '../../../shared/ui/Button';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Loading } from '../../../shared/ui/Loading';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { FeedbackButtons } from '../components/FeedbackButtons';
import { useReflections, useReflectionSettings } from '../hooks/useEvolutionData';

/** 我 › 回顾：每日小结推送开关、立即生成今日小结、历史回顾列表。 */
export function ReflectionsPage() {
  const list = useReflections();
  const settings = useReflectionSettings();
  const dailyNotify = settings.query.data?.dailyNotify ?? false;

  return (
    <>
      <PageHeader
        title="每日回顾"
        left={
          <Link to="/settings" className="px-2 py-1 text-sm text-primary">
            返回
          </Link>
        }
        right={
          <Button
            size="sm"
            variant="ghost"
            onClick={() => settings.generateDaily.mutate()}
            disabled={settings.generateDaily.isPending}
          >
            {settings.generateDaily.isPending ? '生成中…' : '生成今日'}
          </Button>
        }
      />

      <div className="mx-auto flex max-w-content flex-col gap-4 px-4 py-4">
        <div className="flex items-center justify-between rounded-xl border border-border bg-surface px-4 py-3">
          <div className="flex flex-col">
            <span className="text-sm font-medium">每日小结推送（22:30）</span>
            <span className="text-xs text-muted">
              开启后，当天有 ≥ 3 条记录或有提醒时推送今日小结
            </span>
          </div>
          <Button
            size="sm"
            variant={dailyNotify ? 'primary' : 'secondary'}
            onClick={() => settings.update.mutate(!dailyNotify)}
            disabled={settings.update.isPending}
          >
            {dailyNotify ? '已开启' : '已关闭'}
          </Button>
        </div>

        {settings.generateDaily.isError && (
          <p className="rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger">
            {toUserMessage(settings.generateDaily.error)}
          </p>
        )}

        {list.isLoading && <Loading />}
        {list.isError && <ErrorState error={list.error} onRetry={() => void list.refetch()} />}
        {list.data && list.data.items.length === 0 && (
          <Empty message="还没有回顾，每天 22:30 自动为你整理今日小结，也可以点右上角立即生成。" />
        )}

        <div className="flex flex-col gap-3">
          {list.data?.items.map((item) => (
            <article
              key={item.id}
              className="flex flex-col gap-2 rounded-xl border border-border bg-surface p-4"
            >
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">{item.periodStart} 每日小结</h2>
                {item.recordId && (
                  <Link to={`/library/${item.recordId}`} className="text-xs text-primary">
                    查看记录
                  </Link>
                )}
              </div>
              <div className="whitespace-pre-wrap text-sm leading-relaxed">{item.contentMd}</div>
              <FeedbackButtons targetType="reflection" targetId={item.id} />
            </article>
          ))}
        </div>
      </div>
    </>
  );
}
