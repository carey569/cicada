import type { SensitiveItem } from '../model';

/** 一段文字：普通文字，或者标出来的个人信息 */
export interface HighlightSegment {
  /** 在原文里的起始位置（也用作渲染的 key） */
  start: number;
  text: string;
  /** 个人信息的类别；普通文字为 undefined */
  kind: string | undefined;
}

/**
 * 把要发出去的内容切成段，标出其中的个人信息（同一片段出现几次标几次，重叠时取先出现、再取更长的）。
 */
export function highlightItems(
  content: string,
  items: readonly SensitiveItem[],
): HighlightSegment[] {
  const marks: { start: number; end: number; kind: string }[] = [];
  for (const item of items) {
    if (item.text === '') continue;
    let from = content.indexOf(item.text);
    while (from !== -1) {
      marks.push({ start: from, end: from + item.text.length, kind: item.kind });
      from = content.indexOf(item.text, from + item.text.length);
    }
  }
  marks.sort((a, b) => a.start - b.start || b.end - a.end);
  const segments: HighlightSegment[] = [];
  let cursor = 0;
  for (const mark of marks) {
    if (mark.start < cursor) continue;
    if (mark.start > cursor) {
      segments.push({ start: cursor, text: content.slice(cursor, mark.start), kind: undefined });
    }
    segments.push({
      start: mark.start,
      text: content.slice(mark.start, mark.end),
      kind: mark.kind,
    });
    cursor = mark.end;
  }
  if (cursor < content.length) {
    segments.push({ start: cursor, text: content.slice(cursor), kind: undefined });
  }
  return segments;
}
