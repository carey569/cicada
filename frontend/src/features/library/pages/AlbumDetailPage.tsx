import { useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router';
import { errorCode, toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { Button } from '../../../shared/ui/Button';
import { ConfirmDialog } from '../../../shared/ui/ConfirmDialog';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Icon } from '../../../shared/ui/Icon';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { AlbumPhotoGrid } from '../components/AlbumPhotoGrid';
import { TitleEditor } from '../components/TitleEditor';
import { useAlbum } from '../hooks/useAlbum';
import { useDissolveAlbum, useRemoveAlbumPhoto, useRenameAlbum } from '../hooks/useAlbumMutations';
import { formatAlbumSpan } from '../lib/album-span';
import { ALBUM_TITLE_MAX_CHARS, type AlbumPhoto } from '../model';

const ALBUMS_PATH = '/library/albums';

/** 相册详情：改名、看照片（重复的折叠）、移出照片、解散。 */
export function AlbumDetailPage() {
  const { albumId = '' } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const query = useAlbum(albumId);
  const rename = useRenameAlbum(albumId);
  const removePhoto = useRemoveAlbumPhoto(albumId);
  const dissolve = useDissolveAlbum(albumId);
  const [editing, setEditing] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);

  const handleBack = (): void => {
    // 直接打开详情页（没有站内历史）时回到相册列表
    if (location.key === 'default') void navigate(ALBUMS_PATH);
    else void navigate(-1);
  };

  const handleRename = (title: string): void => {
    rename.mutate(title, {
      onSuccess: () => showToast('已改名，之后自动整理不会再改它'),
      onError: (err) => showToast(toUserMessage(err), 'error'),
    });
  };

  const handleRemove = (photo: AlbumPhoto): void => {
    removePhoto.mutate(photo.recordId, {
      onSuccess: ({ removed, albumDeleted }) => {
        if (albumDeleted) {
          showToast('照片都移出了，相册已删除');
          void navigate(ALBUMS_PATH, { replace: true });
          return;
        }
        showToast(removed.length > 1 ? `已移出 ${removed.length} 张（含相似照片）` : '已移出');
      },
      onError: (err) => showToast(toUserMessage(err), 'error'),
    });
  };

  const handleDissolve = (): void => {
    dissolve.mutate(undefined, {
      onSuccess: () => {
        setConfirmOpen(false);
        showToast('已解散，照片还在库里');
        void navigate(ALBUMS_PATH, { replace: true });
      },
      onError: (err) => showToast(toUserMessage(err), 'error'),
    });
  };

  const header = (
    <PageHeader
      title="相册"
      left={
        <Button variant="ghost" size="icon" onClick={handleBack} aria-label="返回">
          <Icon name="back" />
        </Button>
      }
      right={
        query.data && (
          <Button variant="ghost" size="sm" onClick={() => setEditing((on) => !on)}>
            {editing ? '完成' : '管理'}
          </Button>
        )
      }
    />
  );

  if (query.isPending) {
    return (
      <>
        {header}
        <Skeleton rows={4} />
      </>
    );
  }
  if (query.error !== null) {
    return (
      <>
        {header}
        {errorCode(query.error) === 'ALBUM_NOT_FOUND' ? (
          <Empty
            message="相册不存在或已解散"
            action={
              <Link to={ALBUMS_PATH} className="text-primary">
                回到相册列表
              </Link>
            }
          />
        ) : (
          <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        )}
      </>
    );
  }

  const album = query.data;
  const photoCount = album.photos.length;
  return (
    <>
      {header}
      <article className="flex flex-col gap-3 px-4 py-4">
        <TitleEditor
          title={album.title}
          isSaving={rename.isPending}
          onSave={handleRename}
          maxLength={ALBUM_TITLE_MAX_CHARS}
        />
        <p className="text-sm text-muted">
          {formatAlbumSpan(album.startedAt, album.endedAt)} · {photoCount} 张
        </p>
        {album.summary !== '' && <p className="text-fg">{album.summary}</p>}
        {editing && (
          <p className="text-sm text-muted">
            点照片右上角的 × 移出相册；移出的照片还在库里，以后不会再自动归进相册。
          </p>
        )}
        <AlbumPhotoGrid
          photos={album.photos}
          editing={editing}
          busy={removePhoto.isPending}
          onRemove={handleRemove}
        />
        {editing && (
          <Button variant="danger" className="mt-4" onClick={() => setConfirmOpen(true)}>
            解散相册
          </Button>
        )}
      </article>
      <ConfirmDialog
        open={confirmOpen}
        title="解散这个相册？"
        message="照片还在库里，以后不会再自动归进相册。"
        confirmLabel="解散"
        danger
        busy={dissolve.isPending}
        onConfirm={handleDissolve}
        onCancel={() => setConfirmOpen(false)}
      />
    </>
  );
}
