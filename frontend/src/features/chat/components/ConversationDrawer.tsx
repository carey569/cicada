import { Link } from 'react-router';
import { formatShortDateTime } from '../../../shared/lib/format-date';
import { Button } from '../../../shared/ui/Button';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Modal } from '../../../shared/ui/Modal';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { useConversationList } from '../hooks/useConversationList';

export interface ConversationDrawerProps {
  open: boolean;
  currentId: string | undefined;
  onClose: () => void;
}

/** 历史会话抽屉：标题、最后更新时间，分页加载。 */
export function ConversationDrawer({ open, currentId, onClose }: ConversationDrawerProps) {
  const list = useConversationList(open);
  let body;
  if (list.isPending) {
    body = <Skeleton rows={5} />;
  } else if (list.error !== null) {
    body = <ErrorState error={list.error} onRetry={list.refetch} />;
  } else if (list.conversations.length === 0) {
    body = <Empty message="还没有对话。" />;
  } else {
    body = (
      <>
        <ul className="flex flex-col">
          {list.conversations.map((conversation) => (
            <li key={conversation.id}>
              <Link
                to={`/chat/${encodeURIComponent(conversation.id)}`}
                onClick={onClose}
                aria-current={conversation.id === currentId ? 'page' : undefined}
                className={`flex flex-col rounded-md px-3 py-2 ${conversation.id === currentId ? 'bg-primary-soft' : ''}`}
              >
                <span className="truncate font-medium">{conversation.title}</span>
                <span className="truncate text-xs text-muted">
                  {conversation.lastTurnAt && formatShortDateTime(conversation.lastTurnAt)}
                  {conversation.preview !== undefined && ` · ${conversation.preview}`}
                </span>
              </Link>
            </li>
          ))}
        </ul>
        {list.hasNextPage && (
          <Button onClick={list.fetchNextPage} disabled={list.isFetchingNextPage} className="m-2">
            {list.isFetchingNextPage ? '加载中…' : '加载更多'}
          </Button>
        )}
      </>
    );
  }
  return (
    <Modal open={open} title="历史对话" onClose={onClose} placement="drawer">
      {body}
    </Modal>
  );
}
