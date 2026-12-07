export interface HighlightPart {
  /** 在片段中的起始位置（码点），可作为列表 key */
  start: number;
  text: string;
  marked: boolean;
}

/**
 * 按命中区间把片段切成普通 / 高亮两种文字。区间按码点计（与后端 Python 字符串一致），
 * 越界、重叠的区间会被裁剪或忽略。
 */
export function splitHighlights(
  snippet: string,
  ranges: ReadonlyArray<readonly [number, number]>,
): HighlightPart[] {
  const chars = Array.from(snippet);
  const sorted = ranges
    .map(([start, end]): [number, number] => [Math.max(0, start), Math.min(chars.length, end)])
    .filter(([start, end]) => end > start)
    .sort((a, b) => a[0] - b[0]);
  const parts: HighlightPart[] = [];
  let cursor = 0;
  for (const [start, end] of sorted) {
    if (start < cursor) continue;
    if (start > cursor)
      parts.push({ start: cursor, text: chars.slice(cursor, start).join(''), marked: false });
    parts.push({ start, text: chars.slice(start, end).join(''), marked: true });
    cursor = end;
  }
  if (cursor < chars.length) {
    parts.push({ start: cursor, text: chars.slice(cursor).join(''), marked: false });
  }
  return parts;
}
