import { useMemo } from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { CitationContext } from '../lib/citation-context';
import { remarkCitations } from '../lib/remark-citations';
import type { Citation } from '../model';
import { MarkdownLink } from './MarkdownLink';
import { MarkdownSpan } from './MarkdownSpan';

export interface MarkdownAnswerProps {
  text: string;
  citations: readonly Citation[];
}

const COMPONENTS: Components = { a: MarkdownLink, span: MarkdownSpan };
const DISALLOWED = ['img'];

/**
 * 安全的 Markdown 渲染：不启用原始 HTML（不加 rehype-raw），不用 dangerouslySetInnerHTML；
 * 链接沿用 react-markdown 默认的 URL 过滤；不渲染图片（防止被注入的内容借图片地址外泄数据）。
 * 流式过程中 Markdown 可能不完整，直接按当前文本渲染。
 */
export function MarkdownAnswer({ text, citations }: MarkdownAnswerProps) {
  const byId = useMemo(
    () => new Map(citations.map((citation) => [citation.recordId, citation])),
    [citations],
  );
  const knownIds = useMemo(() => new Set(byId.keys()), [byId]);
  return (
    <CitationContext value={byId}>
      <div className="markdown-body break-words">
        <Markdown
          remarkPlugins={[remarkGfm, [remarkCitations, { knownIds }]]}
          components={COMPONENTS}
          disallowedElements={DISALLOWED}
          unwrapDisallowed
        >
          {text}
        </Markdown>
      </div>
    </CitationContext>
  );
}
