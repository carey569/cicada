import { useState } from 'react';
import { Link } from 'react-router';
import { Icon } from '../../../shared/ui/Icon';
import { recordPath, type AlbumPhoto, type AlbumPhotoRef } from '../model';

export interface AlbumPhotoGridProps {
  photos: AlbumPhoto[];
  /** 编辑模式：每张右上角出现「移出」按钮 */
  editing: boolean;
  /** 正在移出照片时禁用按钮 */
  busy: boolean;
  onRemove: (photo: AlbumPhoto) => void;
}

interface TileProps {
  photo: AlbumPhotoRef;
  label: string;
  dimmed?: boolean;
}

function Tile({ photo, label, dimmed = false }: TileProps) {
  return (
    <Link to={recordPath(photo.recordId)} className="block size-full">
      <img
        src={photo.thumbnailUrl}
        alt={label}
        loading="lazy"
        decoding="async"
        className={`size-full object-cover ${dimmed ? 'opacity-80' : ''}`}
      />
    </Link>
  );
}

/**
 * 相册里的照片：三列缩略图，点开进记录详情。
 * 重复照片折叠在最早那张下面，右下角显示「+2」，点它展开；编辑模式下可以移出照片。
 */
export function AlbumPhotoGrid({ photos, editing, busy, onRemove }: AlbumPhotoGridProps) {
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());

  const toggle = (recordId: string): void => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(recordId)) next.delete(recordId);
      else next.add(recordId);
      return next;
    });
  };

  return (
    <ul aria-label="相册里的照片" className="grid grid-cols-3 gap-1">
      {photos.flatMap((photo) => {
        const open = expanded.has(photo.recordId);
        const items = [
          <li
            key={photo.recordId}
            className="relative aspect-square overflow-hidden rounded-sm bg-surface-2"
          >
            <Tile photo={photo} label={photo.title} />
            {photo.duplicates.length > 0 && (
              <button
                type="button"
                onClick={() => toggle(photo.recordId)}
                aria-expanded={open}
                aria-label={`${open ? '收起' : '展开'} ${photo.duplicates.length} 张相似照片`}
                className="absolute right-1 bottom-1 rounded-full bg-overlay px-2 py-0.5 text-xs text-white"
              >
                {open ? '收起' : `+${photo.duplicates.length}`}
              </button>
            )}
            {editing && (
              <button
                type="button"
                onClick={() => onRemove(photo)}
                disabled={busy}
                aria-label={`把「${photo.title}」移出相册`}
                className="absolute top-1 right-1 flex size-8 items-center justify-center rounded-full bg-overlay text-white disabled:opacity-50"
              >
                <Icon name="close" className="size-4" />
              </button>
            )}
          </li>,
        ];
        if (open) {
          items.push(
            ...photo.duplicates.map((duplicate, index) => (
              <li
                key={duplicate.recordId}
                className="relative aspect-square overflow-hidden rounded-sm border-2 border-dashed border-border bg-surface-2"
              >
                <Tile
                  photo={duplicate}
                  label={`「${photo.title}」的相似照片 ${index + 1}`}
                  dimmed
                />
              </li>
            )),
          );
        }
        return items;
      })}
    </ul>
  );
}
