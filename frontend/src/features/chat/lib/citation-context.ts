import { createContext } from 'react';
import type { Citation } from '../model';

/** 当前回答收到的引用（recordId → 引用信息），供 Markdown 里的引用标签显示标题和片段。 */
export const CitationContext = createContext<ReadonlyMap<string, Citation>>(new Map());
