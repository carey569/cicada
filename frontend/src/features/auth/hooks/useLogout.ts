import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router';
import { toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { logout } from '../api';

/** 退出登录：清掉所有缓存的数据，回到登录页。本机离线队列保留，下次登录后继续上传。 */
export function useLogout() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const mutation = useMutation({
    mutationFn: () => logout(),
    onSuccess: () => {
      queryClient.clear();
      void navigate('/login', { replace: true });
    },
    onError: (err) => showToast(toUserMessage(err), 'error'),
  });
  return { logout: () => mutation.mutate(), isPending: mutation.isPending };
}
