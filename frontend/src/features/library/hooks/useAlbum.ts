import { useQuery } from '@tanstack/react-query';
import { fetchAlbum } from '../api';

/** 相册详情。 */
export function useAlbum(albumId: string) {
  return useQuery({
    queryKey: ['albums', 'detail', albumId],
    queryFn: ({ signal }) => fetchAlbum(albumId, signal),
  });
}
