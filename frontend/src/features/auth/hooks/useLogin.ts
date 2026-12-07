import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearchParams } from 'react-router';
import { login } from '../api';
import { safeNextPath } from '../lib/safe-next';

/** 登录：成功后让 ['auth', 'me'] 失效并跳回 next（只接受站内路径），默认首页。 */
export function useLogin() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const mutation = useMutation({
    mutationFn: login,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['auth', 'me'] });
      void navigate(safeNextPath(params.get('next')), { replace: true });
    },
  });
  return {
    submit: (password: string) => mutation.mutate(password),
    isPending: mutation.isPending,
    error: mutation.error,
    reset: mutation.reset,
  };
}
