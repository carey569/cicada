import { toUserMessage } from '../../../shared/api/errors';
import { Button } from '../../../shared/ui/Button';
import { Icon } from '../../../shared/ui/Icon';
import { useResolveApproval } from '../hooks/useResolveApproval';
import { highlightItems } from '../lib/highlight-items';
import type { ApprovalOutcome, ApprovalPrompt } from '../model';

export interface ApprovalCardProps {
  conversationId: string;
  turnId: string;
  approval: ApprovalPrompt;
}

const RESULT_TEXT: Readonly<Record<Exclude<ApprovalOutcome, 'pending'>, string>> = {
  allowed: '已允许，继续搜索',
  denied: '没有发送',
  expired: '超时没有确认，没有发送',
};

/**
 * 「搜索词里可能有个人信息，要把它发给联网搜索吗？」：展示完整的搜索词并标出个人信息，
 * 点「允许」继续，点「不允许」助手就不发送。
 */
export function ApprovalCard({ conversationId, turnId, approval }: ApprovalCardProps) {
  const resolve = useResolveApproval(conversationId);
  const minutes = Math.max(1, Math.round(approval.timeoutSeconds / 60));
  let outcome = approval.outcome;
  if (outcome === 'pending' && resolve.isSuccess) outcome = resolve.data;
  const answer = (allow: boolean): void => {
    resolve.mutate({ turnId, callId: approval.callId, allow });
  };

  return (
    <section
      aria-label="需要你确认"
      className="flex flex-col gap-2 rounded-md border border-warning bg-warning-soft px-3 py-2.5 text-sm"
    >
      <p className="flex items-start gap-1.5 font-medium text-warning">
        <Icon name="search" className="mt-0.5 size-4 shrink-0" />
        <span>{approval.question}</span>
      </p>
      <p className="rounded-sm bg-surface px-2 py-1.5 break-all">
        {highlightItems(approval.content, approval.items).map((segment) =>
          segment.kind === undefined ? (
            <span key={segment.start}>{segment.text}</span>
          ) : (
            <mark
              key={segment.start}
              title={segment.kind}
              className="rounded-xs bg-warning-soft px-0.5 font-medium text-warning"
            >
              {segment.text}
            </mark>
          ),
        )}
      </p>
      {approval.items.length > 0 && (
        <ul className="flex flex-wrap gap-x-3 gap-y-0.5 text-muted">
          {approval.items.map((item) => (
            <li key={item.text}>
              {item.kind}：{item.text}
            </li>
          ))}
        </ul>
      )}
      {approval.note !== '' && <p className="text-muted">{approval.note}</p>}
      {outcome === 'pending' ? (
        <>
          <div className="flex gap-2">
            <Button size="sm" onClick={() => answer(false)} disabled={resolve.isPending}>
              不允许
            </Button>
            <Button
              size="sm"
              variant="primary"
              onClick={() => answer(true)}
              disabled={resolve.isPending}
            >
              允许
            </Button>
          </div>
          {resolve.isError ? (
            <p role="alert" className="text-danger">
              {toUserMessage(resolve.error)}
            </p>
          ) : (
            <p className="text-muted">{minutes} 分钟内不处理就不发送</p>
          )}
        </>
      ) : (
        <p className="text-muted">{RESULT_TEXT[outcome]}</p>
      )}
    </section>
  );
}
