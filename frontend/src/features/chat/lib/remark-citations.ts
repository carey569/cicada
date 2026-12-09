import type { Root } from 'mdast';

/*
 * 回答正文里的引用 [#123]（兼容 [#123, #456]、[#123、#456]，以及全角的【#123】、［#123］、[＃123]）
 * 渲染成可点的小标签。
 * 在 Markdown 语法树（mdast）的文本节点上做替换，不在源文本上做字符串替换：
 * 代码块和行内代码不是文本节点，天然不会被误改。
 * 只有收到过 citation 事件的 id 才渲染成链接，其余按普通文字显示。
 */

const CITATION_GROUP = /[[【［]([#＃]\d+(?:\s*[,，、]\s*[#＃]\d+)*)[\]】］]/g;

export type CitationPart = { type: 'text'; value: string } | { type: 'citation'; recordId: string };

/** 把一段文字切成普通文字和引用。 */
export function splitCitations(text: string, knownIds: ReadonlySet<string>): CitationPart[] {
  const parts: CitationPart[] = [];
  const pushText = (value: string): void => {
    if (value === '') return;
    const last = parts[parts.length - 1];
    if (last?.type === 'text') last.value += value;
    else parts.push({ type: 'text', value });
  };
  let cursor = 0;
  for (const match of text.matchAll(CITATION_GROUP)) {
    const ids = (match[1] ?? '').split(/\s*[,，、]\s*/).map((id) => id.replace(/^[#＃]/, ''));
    if (!ids.some((id) => knownIds.has(id))) continue;
    const start = match.index;
    pushText(text.slice(cursor, start));
    ids.forEach((id, index) => {
      if (index > 0) pushText(' ');
      if (knownIds.has(id)) parts.push({ type: 'citation', recordId: id });
      else pushText(`[#${id}]`);
    });
    cursor = start + match[0].length;
  }
  pushText(text.slice(cursor));
  return parts;
}

/** 本插件只关心的节点结构（mdast 节点都满足它） */
interface MdNode {
  type: string;
  value?: string;
  children?: MdNode[];
  data?: unknown;
}

/** 不往里找引用的节点：链接里再套链接没有意义 */
const SKIP_TYPES = new Set(['link', 'linkReference']);

/** 引用节点：经 remark-rehype 变成 <span data-record-id="123">#123</span>，由组件渲染成链接 */
function citationNode(recordId: string): MdNode {
  return {
    type: 'cicadaCitation',
    value: `[#${recordId}]`,
    data: {
      hName: 'span',
      hProperties: { dataRecordId: recordId },
      hChildren: [{ type: 'text', value: `#${recordId}` }],
    },
  };
}

function transform(node: MdNode, knownIds: ReadonlySet<string>): void {
  if (!node.children || SKIP_TYPES.has(node.type)) return;
  let changed = false;
  const next: MdNode[] = [];
  for (const child of node.children) {
    if (child.type === 'text' && child.value !== undefined) {
      const parts = splitCitations(child.value, knownIds);
      if (parts.every((part) => part.type === 'text')) {
        next.push(child);
        continue;
      }
      changed = true;
      for (const part of parts) {
        next.push(
          part.type === 'text' ? { type: 'text', value: part.value } : citationNode(part.recordId),
        );
      }
    } else {
      transform(child, knownIds);
      next.push(child);
    }
  }
  if (changed) node.children = next;
}

export interface RemarkCitationsOptions {
  knownIds: ReadonlySet<string>;
}

/** remark 插件：把文本节点里的 [#id] 拆成引用节点。 */
export function remarkCitations(options: RemarkCitationsOptions) {
  return (tree: Root): void => {
    const root: MdNode = tree;
    transform(root, options.knownIds);
  };
}
