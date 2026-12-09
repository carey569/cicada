import { describe, expect, it } from 'vitest';
import { splitCitations } from './remark-citations';

const known = new Set(['123', '126', '130']);

describe('splitCitations', () => {
  it('把收到过 citation 事件的 [#id] 拆成引用', () => {
    expect(splitCitations('你上周跑了 3 次 [#123]，合计 15 公里', known)).toEqual([
      { type: 'text', value: '你上周跑了 3 次 ' },
      { type: 'citation', recordId: '123' },
      { type: 'text', value: '，合计 15 公里' },
    ]);
  });

  it('连续引用和 [#123, #126]、[#123、#130] 写法', () => {
    expect(splitCitations('[#123][#126]', known)).toEqual([
      { type: 'citation', recordId: '123' },
      { type: 'citation', recordId: '126' },
    ]);
    expect(splitCitations('见 [#123, #126]', known)).toEqual([
      { type: 'text', value: '见 ' },
      { type: 'citation', recordId: '123' },
      { type: 'text', value: ' ' },
      { type: 'citation', recordId: '126' },
    ]);
    expect(splitCitations('[#123、#130]', known).filter((p) => p.type === 'citation')).toHaveLength(
      2,
    );
  });

  it('全角括号【#123】、［#126］和全角 ＃ 也算引用', () => {
    expect(splitCitations('黄山云海【#123】【#126】，另见［#130］和 [＃123]', known)).toEqual([
      { type: 'text', value: '黄山云海' },
      { type: 'citation', recordId: '123' },
      { type: 'citation', recordId: '126' },
      { type: 'text', value: '，另见' },
      { type: 'citation', recordId: '130' },
      { type: 'text', value: '和 ' },
      { type: 'citation', recordId: '123' },
    ]);
  });

  it('没有收到过 citation 事件的 id 按普通文字显示', () => {
    expect(splitCitations('查无此条 [#999]', known)).toEqual([
      { type: 'text', value: '查无此条 [#999]' },
    ]);
    expect(splitCitations('[#123, #999]', known)).toEqual([
      { type: 'citation', recordId: '123' },
      { type: 'text', value: ' [#999]' },
    ]);
  });
});
