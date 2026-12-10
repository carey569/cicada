import { useEffect, useRef } from 'react';
import { Button } from '../../../shared/ui/Button';
import type { DisplayTurn } from '../model';
import { AssistantMessage } from './AssistantMessage';
import { SuggestedQuestions } from './SuggestedQuestions';
import { UserMessage } from './UserMessage';

export interface MessageListProps {
  conversationId: string | undefined;
  turns: DisplayTurn[];
  isStreaming: boolean;
  hasEarlier: boolean;
  isLoadingEarlier: boolean;
  onLoadEarlier: () => void;
  onRetry: (userText: string) => void;
  onPickSuggestion: (question: string) => void;
  onNewConversation: () => void;
}

const STICK_TO_BOTTOM_PX = 120;

/** 消息列表：用户消息 + 助手回答；新内容到达时，如果已经在底部附近就跟着滚动。 */
export function MessageList({
  conversationId,
  turns,
  isStreaming,
  hasEarlier,
  isLoadingEarlier,
  onLoadEarlier,
  onRetry,
  onPickSuggestion,
  onNewConversation,
}: MessageListProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const scrolledKeyRef = useRef('');
  const last = turns[turns.length - 1];
  const lastIsLocal = last?.isLocal === true;
  // 概括需要跟随滚动的变化：轮数、最后一轮的文字长度和状态
  const contentKey = `${turns.length}:${last?.text.length ?? 0}:${last?.status ?? ''}`;

  useEffect(() => {
    if (scrolledKeyRef.current === contentKey) return;
    scrolledKeyRef.current = contentKey;
    const container = containerRef.current;
    if (!container) return;
    const distance = container.scrollHeight - container.scrollTop - container.clientHeight;
    if (distance < STICK_TO_BOTTOM_PX || lastIsLocal) {
      container.scrollTop = container.scrollHeight;
    }
  }, [contentKey, lastIsLocal]);

  return (
    <div ref={containerRef} className="min-h-0 flex-1 overflow-y-auto">
      {turns.length === 0 ? (
        <SuggestedQuestions onPick={onPickSuggestion} />
      ) : (
        <div className="mx-auto flex max-w-content flex-col gap-4 px-4 py-4">
          {hasEarlier && (
            <Button
              variant="ghost"
              size="sm"
              onClick={onLoadEarlier}
              disabled={isLoadingEarlier}
              className="self-center"
            >
              {isLoadingEarlier ? '加载中…' : '加载更早的对话'}
            </Button>
          )}
          {turns.map((turn) => (
            <div key={turn.key} className="flex flex-col gap-3">
              <UserMessage text={turn.userText} />
              <AssistantMessage
                conversationId={conversationId}
                turn={turn}
                canRetry={!isStreaming}
                onRetry={onRetry}
                onNewConversation={onNewConversation}
              />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
