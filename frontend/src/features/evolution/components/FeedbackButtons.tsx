import { useState } from 'react';
import { toUserMessage } from '../../../shared/api/errors';
import { Button } from '../../../shared/ui/Button';
import { useSubmitFeedback } from '../hooks/useEvolutionData';

export interface FeedbackButtonsProps {
  targetType: 'message' | 'reflection';
  targetId: string;
}

/** 回答 / 回顾底部的 👍 / 👎 显式反馈条（👎 可附一句改进原因）。 */
export function FeedbackButtons({ targetType, targetId }: FeedbackButtonsProps) {
  const mutation = useSubmitFeedback();
  const [chosen, setChosen] = useState<-1 | 1 | undefined>(undefined);
  const [askingReason, setAskingReason] = useState(false);
  const [comment, setComment] = useState('');

  const handleThumb = (value: -1 | 1) => {
    if (value === 1) {
      setAskingReason(false);
      mutation.mutate(
        { targetType, targetId, value: 1 },
        {
          onSuccess: () => setChosen(1),
        },
      );
    } else {
      setAskingReason(true);
    }
  };

  const handleSubmitNegative = () => {
    mutation.mutate(
      { targetType, targetId, value: -1, comment: comment.trim() || undefined },
      {
        onSuccess: () => {
          setChosen(-1);
          setAskingReason(false);
          setComment('');
        },
      },
    );
  };

  return (
    <div className="flex flex-col gap-2 pt-1">
      <div className="flex items-center gap-2 text-xs text-muted">
        <button
          type="button"
          onClick={() => handleThumb(1)}
          disabled={mutation.isPending}
          aria-label="有帮助"
          className={`rounded-md px-2 py-1 transition ${
            chosen === 1
              ? 'bg-primary/15 font-medium text-primary'
              : 'hover:bg-surface-2 text-muted'
          }`}
        >
          👍 {chosen === 1 ? '已点赞' : ''}
        </button>
        <button
          type="button"
          onClick={() => handleThumb(-1)}
          disabled={mutation.isPending}
          aria-label="不够好"
          className={`rounded-md px-2 py-1 transition ${
            chosen === -1
              ? 'bg-danger-soft font-medium text-danger'
              : 'hover:bg-surface-2 text-muted'
          }`}
        >
          👎 {chosen === -1 ? '已反馈' : ''}
        </button>
        {mutation.isError && <span className="text-danger">{toUserMessage(mutation.error)}</span>}
      </div>

      {askingReason && (
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-2.5">
          <input
            type="text"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="说说哪里不够好（可选，例如：没引用上周的记录）"
            className="w-full rounded-md border border-border bg-bg px-2.5 py-1.5 text-sm text-fg outline-none focus:border-primary"
          />
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => setAskingReason(false)}>
              取消
            </Button>
            <Button
              size="sm"
              variant="primary"
              onClick={handleSubmitNegative}
              disabled={mutation.isPending}
            >
              提交反馈
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
