import type { Element } from 'hast';
import { useContext, type HTMLAttributes } from 'react';
import { CitationContext } from '../lib/citation-context';
import { CitationChip } from './CitationChip';

export interface MarkdownSpanProps extends HTMLAttributes<HTMLSpanElement> {
  node?: Element | undefined;
}

/** react-markdown 的 <span>：由 remarkCitations 生成的引用节点渲染成 CitationChip。 */
export function MarkdownSpan({ node, children, ...rest }: MarkdownSpanProps) {
  const citations = useContext(CitationContext);
  const recordId = node?.properties.dataRecordId;
  if (typeof recordId === 'string') {
    return <CitationChip recordId={recordId} citation={citations.get(recordId)} />;
  }
  return <span {...rest}>{children}</span>;
}
