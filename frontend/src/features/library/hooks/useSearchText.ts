import { useEffect, useRef, useState } from 'react';
import { useDebouncedValue } from '../../../shared/lib/useDebouncedValue';

export const SEARCH_DEBOUNCE_MS = 300;

/**
 * 搜索框的输入值：停止输入 300 ms 后提交到 URL。
 * URL 里的关键词从外部变化（例如浏览器返回）时，输入框跟着更新。
 */
export function useSearchText(
  committed: string,
  commit: (value: string) => void,
): [string, (value: string) => void] {
  const [input, setInput] = useState(committed);
  const [previousCommitted, setPreviousCommitted] = useState(committed);
  if (committed !== previousCommitted) {
    setPreviousCommitted(committed);
    setInput(committed);
  }

  const debounced = useDebouncedValue(input, SEARCH_DEBOUNCE_MS);
  const commitRef = useRef(commit);
  useEffect(() => {
    commitRef.current = commit;
  }, [commit]);

  useEffect(() => {
    const value = debounced.trim();
    // 只在输入已经稳定（防抖值追上输入）且与 URL 不同时提交
    if (debounced === input && value !== committed) commitRef.current(value);
  }, [debounced, input, committed]);

  return [input, setInput];
}
