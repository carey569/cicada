import { useQuery } from '@tanstack/react-query';
import { setUserTimeZone } from '../../../shared/lib/timezone';
import { fetchMe } from '../api';

const FIVE_MINUTES = 5 * 60 * 1000;

/** 当前会话（查询键 ['auth', 'me']）。拿到后设置用户时区，时间显示和提醒输入都按它理解。 */
export function useSession() {
  return useQuery({
    queryKey: ['auth', 'me'],
    queryFn: async ({ signal }) => {
      const session = await fetchMe(signal);
      setUserTimeZone(session.timeZone);
      return session;
    },
    staleTime: FIVE_MINUTES,
    retry: false,
  });
}
