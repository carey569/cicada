import { Link } from 'react-router';
import { Icon } from '../../../shared/ui/Icon';
import { formatAlbumSpan } from '../lib/album-span';
import { albumPath, type AlbumSummary } from '../model';

export interface AlbumCardProps {
  album: AlbumSummary;
}

/** 相册列表的一项：封面、标题、时间范围、张数。 */
export function AlbumCard({ album }: AlbumCardProps) {
  return (
    <li>
      <Link to={albumPath(album.id)} className="flex flex-col gap-1.5">
        <div className="aspect-[4/3] overflow-hidden rounded-md bg-surface-2">
          {album.coverUrl !== undefined ? (
            <img
              src={album.coverUrl}
              alt=""
              loading="lazy"
              decoding="async"
              className="size-full object-cover"
            />
          ) : (
            <div className="flex size-full items-center justify-center text-muted">
              <Icon name="image" />
            </div>
          )}
        </div>
        <span className="truncate font-medium">{album.title}</span>
        <span className="text-sm text-muted">
          {formatAlbumSpan(album.startedAt, album.endedAt)} · {album.photoCount} 张
        </span>
      </Link>
    </li>
  );
}
