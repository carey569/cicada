import { useState } from 'react';
import { formatBytes } from '../../../shared/lib/format-number';
import { Button } from '../../../shared/ui/Button';
import { Modal } from '../../../shared/ui/Modal';
import type { RecordDetail } from '../model';

export interface RecordContentViewProps {
  record: RecordDetail;
  /** 分段读取时追加的正文 */
  extraContent: string;
  hasMoreContent: boolean;
  isLoadingMore: boolean;
  onLoadMore: () => void;
}

const COLLAPSE_CHARS = 1500;
const COLLAPSE_LINES = 30;

function isLong(text: string): boolean {
  return text.length > COLLAPSE_CHARS || text.split('\n').length > COLLAPSE_LINES;
}

/** 按类型展示原文：文字、语音（播放器 + 转写）、图片（点击全屏 + 识别文字）、链接、文件。 */
export function RecordContentView({
  record,
  extraContent,
  hasMoreContent,
  isLoadingMore,
  onLoadMore,
}: RecordContentViewProps) {
  const [expanded, setExpanded] = useState(false);
  const [imageOpen, setImageOpen] = useState(false);
  const text = (record.content ?? record.rawText ?? '') + extraContent;
  const collapsible = isLong(text);

  return (
    <div className="flex flex-col gap-3">
      {record.kind === 'audio' && record.file && (
        <audio controls preload="none" src={record.file.url} className="w-full">
          <a href={record.file.url}>下载录音</a>
        </audio>
      )}
      {record.kind === 'image' && record.file && (
        <>
          <button
            type="button"
            onClick={() => setImageOpen(true)}
            className="block overflow-hidden rounded-md border border-border"
            aria-label="查看大图"
          >
            <img
              src={record.file.displayUrl}
              alt={record.title}
              className="max-h-80 w-full object-contain"
            />
          </button>
          <Modal
            open={imageOpen}
            title={record.title}
            onClose={() => setImageOpen(false)}
            placement="dialog"
          >
            <img
              src={record.file.displayUrl}
              alt={record.title}
              className="max-h-[75dvh] w-full object-contain"
            />
            {record.file.displayUrl !== record.file.url && (
              <a
                href={record.file.url}
                download={record.file.name}
                className="mt-2 block text-sm text-primary underline"
              >
                下载原图
              </a>
            )}
            <Button variant="secondary" onClick={() => setImageOpen(false)} className="mt-3">
              关闭
            </Button>
          </Modal>
        </>
      )}
      {record.kind === 'link' && record.sourceUrl !== undefined && (
        <a
          href={record.sourceUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="break-all text-primary underline"
        >
          {record.webSiteName ?? record.sourceUrl}
        </a>
      )}
      {record.kind === 'file' && record.file && (
        <div className="flex items-center justify-between gap-3 rounded-md border border-border p-3">
          <div className="min-w-0">
            <p className="truncate font-medium">{record.file.name}</p>
            <p className="text-sm text-muted">{formatBytes(record.file.size)}</p>
          </div>
          <a
            href={record.file.url}
            download={record.file.name}
            className="shrink-0 rounded-md bg-surface-2 px-3 py-2 text-sm"
          >
            下载
          </a>
        </div>
      )}
      {record.note !== undefined && record.note !== '' && record.kind !== 'text' && (
        <p className="rounded-md bg-surface-2 p-3 text-sm">附言：{record.note}</p>
      )}
      {text !== '' && (
        <div>
          <p
            className={`whitespace-pre-wrap break-words ${collapsible && !expanded ? 'line-clamp-[30]' : ''}`}
          >
            {text}
          </p>
          {collapsible && (
            <Button variant="ghost" size="sm" onClick={() => setExpanded((value) => !value)}>
              {expanded ? '收起' : '展开全部'}
            </Button>
          )}
          {hasMoreContent && (expanded || !collapsible) && (
            <Button variant="secondary" size="sm" onClick={onLoadMore} disabled={isLoadingMore}>
              {isLoadingMore ? '加载中…' : '加载更多正文'}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
