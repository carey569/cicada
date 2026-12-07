import type { RecordKind } from '../../library';
import type { PendingCapture } from '../model';

const TITLE_CHARS = 40;

/** 本地条目显示成哪种记录类型。 */
export function pendingKind(item: PendingCapture): RecordKind {
  if (item.kind === 'text')
    return /^https?:\/\/\S+$/i.test((item.text ?? '').trim()) ? 'link' : 'text';
  const mime = item.mime ?? '';
  if (mime.startsWith('audio/')) return 'audio';
  if (mime.startsWith('image/')) return 'image';
  return 'file';
}

/** 本地条目的标题：文字取前 40 字，文件取附言或文件名。 */
export function pendingTitle(item: PendingCapture): string {
  const text = (item.text ?? '').trim();
  if (text !== '') return Array.from(text).slice(0, TITLE_CHARS).join('');
  return item.fileName ?? '文件';
}
