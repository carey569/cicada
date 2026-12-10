import { describe, expect, it } from 'vitest';
import { highlightItems } from './highlight-items';

describe('highlightItems', () => {
  it('标出个人信息，其余原样保留', () => {
    expect(
      highlightItems('张伟 糖尿病 用药', [
        { text: '张伟', kind: '姓名+病情' },
        { text: '糖尿病', kind: '姓名+病情' },
      ]),
    ).toEqual([
      { start: 0, text: '张伟', kind: '姓名+病情' },
      { start: 2, text: ' ', kind: undefined },
      { start: 3, text: '糖尿病', kind: '姓名+病情' },
      { start: 6, text: ' 用药', kind: undefined },
    ]);
  });

  it('同一片段出现多次都标出；重叠的取先出现、更长的', () => {
    expect(
      highlightItems('138 和 138123', [
        { text: '138', kind: '短' },
        { text: '138123', kind: '长' },
      ]),
    ).toEqual([
      { start: 0, text: '138', kind: '短' },
      { start: 3, text: ' 和 ', kind: undefined },
      { start: 6, text: '138123', kind: '长' },
    ]);
  });

  it('没有个人信息或找不到时整段返回', () => {
    const whole = [{ start: 0, text: '合肥 天气', kind: undefined }];
    expect(highlightItems('合肥 天气', [])).toEqual(whole);
    expect(highlightItems('合肥 天气', [{ text: '北京', kind: '地点' }])).toEqual(whole);
  });
});
