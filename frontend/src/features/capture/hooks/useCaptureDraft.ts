import { useEffect, useState } from 'react';
import { readLocal, removeLocal, writeLocal } from '../../../shared/lib/storage';

export const DRAFT_KEY = 'cicada.capture.draft';
const SAVE_DELAY_MS = 500;

/** 输入框草稿：每 500 ms 存一次 localStorage，App 被杀掉也不丢字；保存成功后清空。 */
export function useCaptureDraft(): {
  text: string;
  setText: (text: string) => void;
  clear: () => void;
} {
  const [text, setText] = useState(() => readLocal(DRAFT_KEY) ?? '');

  useEffect(() => {
    const timer = setTimeout(() => {
      if (text === '') removeLocal(DRAFT_KEY);
      else writeLocal(DRAFT_KEY, text);
    }, SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [text]);

  return {
    text,
    setText,
    clear: () => {
      setText('');
      removeLocal(DRAFT_KEY);
    },
  };
}
