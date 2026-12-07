import { describe, expect, it } from 'vitest';
import { splitHighlights } from './highlight';

describe('splitHighlights', () => {
  it('按码点区间切出高亮部分，越界和重叠的区间被裁剪或忽略', () => {
    expect(splitHighlights('今天早上跑了 5 公里', [[4, 6]])).toEqual([
      { start: 0, text: '今天早上', marked: false },
      { start: 4, text: '跑了', marked: true },
      { start: 6, text: ' 5 公里', marked: false },
    ]);
    expect(
      splitHighlights('ab😀cd', [
        [2, 3],
        [2, 4],
        [9, 12],
      ]).map((part) => part.text),
    ).toEqual(['ab', '😀', 'cd']);
  });
});
