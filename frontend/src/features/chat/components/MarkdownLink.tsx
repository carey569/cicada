import type { AnchorHTMLAttributes } from 'react';

export interface MarkdownLinkProps extends AnchorHTMLAttributes<HTMLAnchorElement> {
  node?: unknown;
}

/** 回答里的普通链接：外链在新窗口打开，不带来源信息。 */
export function MarkdownLink({ node: _node, href, children, ...rest }: MarkdownLinkProps) {
  const internal = href?.startsWith('/') === true && !href.startsWith('//');
  return internal ? (
    <a href={href} {...rest}>
      {children}
    </a>
  ) : (
    <a href={href} target="_blank" rel="noopener noreferrer" {...rest}>
      {children}
    </a>
  );
}
