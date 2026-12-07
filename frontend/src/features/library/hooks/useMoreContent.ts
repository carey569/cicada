import { useState } from 'react';
import { toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { fetchRecord } from '../api';

export interface UseMoreContent {
  extra: string;
  nextOffset: number | undefined;
  isLoading: boolean;
  loadMore: () => void;
}

/** 长正文分段读取：详情第一次只返回前 2 万字，点「加载更多正文」再取后面的。 */
export function useMoreContent(
  recordId: string,
  initialNextOffset: number | undefined,
): UseMoreContent {
  const [extra, setExtra] = useState('');
  const [nextOffset, setNextOffset] = useState<number | undefined>(undefined);
  const [isLoading, setIsLoading] = useState(false);
  const offset = extra === '' ? initialNextOffset : nextOffset;

  const loadMore = (): void => {
    if (offset === undefined || isLoading) return;
    setIsLoading(true);
    fetchRecord(recordId, undefined, offset)
      .then((detail) => {
        setExtra((previous) => previous + (detail.content ?? ''));
        setNextOffset(detail.contentNextOffset);
      })
      .catch((err: unknown) => showToast(toUserMessage(err), 'error'))
      .finally(() => setIsLoading(false));
  };

  return { extra, nextOffset: offset, isLoading, loadMore };
}
