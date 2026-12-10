import { useEffect, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router';
import { errorCode } from '../../../shared/api/errors';
import { Button } from '../../../shared/ui/Button';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Icon } from '../../../shared/ui/Icon';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { ChatComposer } from '../components/ChatComposer';
import { ConversationDrawer } from '../components/ConversationDrawer';
import { MessageList } from '../components/MessageList';
import { useChatStream } from '../hooks/useChatStream';
import { useConversation } from '../hooks/useConversation';
import { useEarlierTurns } from '../hooks/useEarlierTurns';
import { toDisplayTurns } from '../lib/display-turns';

/** 问：对话界面，流式输出；/chat 是新对话，/chat/:conversationId 是已有会话。 */
export function ChatPage() {
  const { conversationId } = useParams();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  // 「就这条记录提问」带来的预填内容（?prefill=），读一次后从地址里去掉
  const [input, setInput] = useState(() => params.get('prefill') ?? '');
  const [drawerOpen, setDrawerOpen] = useState(false);
  const chat = useChatStream(conversationId);
  const detail = useConversation(conversationId, chat.isStreaming);
  const earlier = useEarlierTurns(conversationId, detail.data?.hasMoreTurns ?? false);

  useEffect(() => {
    if (!params.has('prefill')) return;
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.delete('prefill');
        return next;
      },
      { replace: true },
    );
  }, [params, setParams]);

  const turns = toDisplayTurns([...earlier.turns, ...(detail.data?.turns ?? [])], chat.pending);

  const handleSend = (): void => {
    const text = input;
    if (text.trim() === '') return;
    setInput('');
    void chat.send(text);
  };

  const startNewConversation = (): void => {
    void navigate('/chat');
  };

  let body;
  if (conversationId !== undefined && detail.isPending && !chat.pending) {
    body = (
      <div className="min-h-0 flex-1">
        <Skeleton rows={4} label="正在加载对话" />
      </div>
    );
  } else if (detail.error !== null && !chat.pending) {
    const notFound = errorCode(detail.error) === 'CONVERSATION_NOT_FOUND';
    body = (
      <div className="min-h-0 flex-1">
        <ErrorState
          error={detail.error}
          onRetry={notFound ? undefined : () => void detail.refetch()}
          action={
            notFound && (
              <Button variant="primary" onClick={startNewConversation}>
                开始新对话
              </Button>
            )
          }
        />
      </div>
    );
  } else {
    body = (
      <MessageList
        conversationId={conversationId}
        turns={turns}
        isStreaming={chat.isStreaming}
        hasEarlier={earlier.hasMore}
        isLoadingEarlier={earlier.isLoading}
        onLoadEarlier={earlier.loadMore}
        onRetry={(text) => void chat.send(text)}
        onPickSuggestion={setInput}
        onNewConversation={startNewConversation}
      />
    );
  }

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title={detail.data?.title ?? '新对话'}
        left={
          <Button
            variant="ghost"
            size="icon"
            aria-label="历史对话"
            onClick={() => setDrawerOpen(true)}
          >
            <Icon name="menu" />
          </Button>
        }
        right={
          <Button variant="ghost" size="icon" aria-label="新对话" onClick={startNewConversation}>
            <Icon name="plus" />
          </Button>
        }
      />
      {body}
      <ChatComposer
        value={input}
        onChange={setInput}
        onSend={handleSend}
        onStop={chat.stop}
        isStreaming={chat.isStreaming}
      />
      <ConversationDrawer
        open={drawerOpen}
        currentId={conversationId}
        onClose={() => setDrawerOpen(false)}
      />
    </div>
  );
}
