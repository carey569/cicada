import { Button } from '../../../shared/ui/Button';
import { FeedbackButtons } from '../../evolution';
import { ReminderCard } from '../../reminders';
import type { DisplayTurn } from '../model';
import { ApprovalCard } from './ApprovalCard';
import { CitationCard } from './CitationCard';
import { MarkdownAnswer } from './MarkdownAnswer';
import { ToolStatusLine } from './ToolStatusLine';

export interface AssistantMessageProps {
  /** 确认卡片要用；新对话还没建好时为 undefined */
  conversationId: string | undefined;
  turn: DisplayTurn;
  canRetry: boolean;
  onRetry: (userText: string) => void;
  onNewConversation: () => void;
}

/** 助手的回答：工具状态、待确认的操作、思考中、正文、引用卡片、提醒卡片、停止 / 出错提示。 */
export function AssistantMessage({
  conversationId,
  turn,
  canRetry,
  onRetry,
  onNewConversation,
}: AssistantMessageProps) {
  const waiting = turn.status === 'streaming' && turn.text === '';
  return (
    <div className="flex flex-col gap-2">
      {turn.tools.map((tool) => (
        <ToolStatusLine key={tool.callId} tool={tool} />
      ))}
      {conversationId !== undefined &&
        turn.turnId !== undefined &&
        turn.approvals.map((approval) => (
          <ApprovalCard
            key={approval.callId}
            conversationId={conversationId}
            turnId={turn.turnId ?? ''}
            approval={approval}
          />
        ))}
      {waiting && (turn.thinking || turn.tools.length === 0) && (
        <p className="animate-pulse text-sm text-muted">思考中…</p>
      )}
      {turn.status === 'running' && turn.text === '' && (
        <p className="animate-pulse text-sm text-muted">回答生成中…</p>
      )}
      {turn.text !== '' && <MarkdownAnswer text={turn.text} citations={turn.citations} />}
      {turn.citations.length > 0 && (
        <div className="flex flex-col gap-1.5" aria-label="引用的记录">
          {turn.citations.map((citation) => (
            <CitationCard key={citation.recordId} citation={citation} />
          ))}
        </div>
      )}
      {turn.reminders.map((reminder) => (
        <ReminderCard
          key={reminder.reminderId}
          reminderId={reminder.reminderId}
          title={reminder.title}
          nextFireAt={reminder.nextFireAt}
          rrule={reminder.rrule}
        />
      ))}
      {turn.status === 'done' && turn.turnId !== undefined && turn.text !== '' && (
        <FeedbackButtons targetType="message" targetId={turn.turnId} />
      )}
      {turn.status === 'stopped' && <p className="text-sm text-muted">已停止</p>}
      {turn.status === 'error' && (
        <div
          role="alert"
          className="flex flex-col gap-2 rounded-md bg-danger-soft px-3 py-2 text-sm"
        >
          <p className="text-danger">
            {turn.error?.message ?? '回答失败'}
            {turn.error?.requestId !== undefined && `（请求编号：${turn.error.requestId}）`}
          </p>
          <div className="flex gap-2">
            {canRetry && (
              <Button size="sm" onClick={() => onRetry(turn.userText)}>
                重试
              </Button>
            )}
            {turn.error?.code === 'MODEL_UNAVAILABLE' && (
              <Button size="sm" variant="primary" onClick={onNewConversation}>
                新建对话
              </Button>
            )}
          </div>
        </div>
      )}
      {turn.isLocal && (
        // 流式过程中不逐字播报，回答完成后才播报一次
        <div aria-live="polite" className="sr-only">
          {turn.status === 'done' ? turn.text : ''}
        </div>
      )}
    </div>
  );
}
