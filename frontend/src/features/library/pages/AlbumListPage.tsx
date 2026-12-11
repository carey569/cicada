import { useNavigate } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { Button } from '../../../shared/ui/Button';
import { Empty } from '../../../shared/ui/Empty';
import { ErrorState } from '../../../shared/ui/ErrorState';
import { Icon } from '../../../shared/ui/Icon';
import { PageHeader } from '../../../shared/ui/PageHeader';
import { Skeleton } from '../../../shared/ui/Skeleton';
import { AlbumCard } from '../components/AlbumCard';
import { useAlbumList } from '../hooks/useAlbumList';
import { useOrganizeAlbums } from '../hooks/useAlbumMutations';

/** 相册：照片每天夜里自动按「同一件事」归成相册；也可以点「现在整理」。 */
export function AlbumListPage() {
  const navigate = useNavigate();
  const list = useAlbumList();
  const organize = useOrganizeAlbums();
  const organizing = list.organizing || organize.isPending;

  const handleOrganize = (): void => {
    organize.mutate(undefined, {
      onSuccess: ({ queued }) =>
        showToast(queued ? '开始整理，整理好的相册会出现在这里' : '已经在整理了，请稍候'),
      onError: (err) => showToast(toUserMessage(err), 'error'),
    });
  };

  let body;
  if (list.isPending) {
    body = <Skeleton rows={4} />;
  } else if (list.error !== null) {
    body = <ErrorState error={list.error} onRetry={list.refetch} />;
  } else if (list.albums.length === 0) {
    body = (
      <Empty
        message={
          organizing
            ? '正在整理，稍等一会儿…'
            : '还没有相册。照片每天夜里会自动整理，也可以点「现在整理」。'
        }
      />
    );
  } else {
    body = (
      <>
        <ul aria-label="相册列表" className="grid grid-cols-2 gap-x-3 gap-y-4 px-4 py-4">
          {list.albums.map((album) => (
            <AlbumCard key={album.id} album={album} />
          ))}
        </ul>
        {list.hasNextPage && (
          <div className="flex justify-center p-4">
            <Button onClick={list.fetchNextPage} disabled={list.isFetchingNextPage}>
              {list.isFetchingNextPage ? '加载中…' : '加载更多'}
            </Button>
          </div>
        )}
      </>
    );
  }

  return (
    <>
      <PageHeader
        title="相册"
        left={
          <Button
            variant="ghost"
            size="icon"
            onClick={() => void navigate('/library')}
            aria-label="返回库"
          >
            <Icon name="back" />
          </Button>
        }
        right={
          <Button variant="ghost" size="sm" onClick={handleOrganize} disabled={organizing}>
            {organizing ? '整理中…' : '现在整理'}
          </Button>
        }
      />
      {organizing && list.albums.length > 0 && (
        <p
          role="status"
          className="mx-4 mt-3 rounded-sm bg-primary-soft px-3 py-2 text-sm text-primary"
        >
          正在整理照片，新相册会自动出现
        </p>
      )}
      {body}
    </>
  );
}
