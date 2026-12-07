import { splitHighlights } from '../lib/highlight';

export interface HighlightedTextProps {
  text: string;
  highlights: Array<[number, number]>;
}

/** 搜索命中片段，命中的词用 <mark> 标出。 */
export function HighlightedText({ text, highlights }: HighlightedTextProps) {
  return (
    <>
      {splitHighlights(text, highlights).map((part) =>
        part.marked ? (
          <mark key={part.start} className="rounded-sm bg-mark px-0.5 text-fg">
            {part.text}
          </mark>
        ) : (
          <span key={part.start}>{part.text}</span>
        ),
      )}
    </>
  );
}
