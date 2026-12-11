import { useMutation, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { dissolveAlbum, organizeAlbums, removeAlbumPhoto, renameAlbum } from '../api';

/** 相册变了：相册列表要刷新；照片记录上的「所在相册」也跟着变，记录也刷新。 */
async function refreshAlbumsAndRecords(queryClient: QueryClient): Promise<void> {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ['albums'] }),
    queryClient.invalidateQueries({ queryKey: ['records'] }),
  ]);
}

/** 现在整理照片（入队整理任务）。 */
export function useOrganizeAlbums() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: organizeAlbums,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['albums', 'list'] }),
  });
}

/** 改名。 */
export function useRenameAlbum(albumId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (title: string) => renameAlbum(albumId, title),
    onSuccess: (detail) => {
      queryClient.setQueryData(['albums', 'detail', albumId], detail);
      return refreshAlbumsAndRecords(queryClient);
    },
  });
}

/** 移出一张照片（连同折叠在它下面的重复照片）。 */
export function useRemoveAlbumPhoto(albumId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (recordId: string) => removeAlbumPhoto(albumId, recordId),
    onSuccess: () => refreshAlbumsAndRecords(queryClient),
  });
}

/** 解散相册。 */
export function useDissolveAlbum(albumId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => dissolveAlbum(albumId),
    onSuccess: async () => {
      queryClient.removeQueries({ queryKey: ['albums', 'detail', albumId] });
      await refreshAlbumsAndRecords(queryClient);
    },
  });
}
