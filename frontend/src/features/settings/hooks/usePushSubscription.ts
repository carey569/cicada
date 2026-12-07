import { useMutation, useQueryClient } from '@tanstack/react-query';
import { isApiError, toUserMessage } from '../../../shared/api/errors';
import { showToast } from '../../../shared/lib/toast';
import { sendTestPush } from '../api';
import { disablePush, enablePush, storedSubscriptionId } from '../push-client';
import type { PushStatus } from '../model';
import { usePushStatus } from './usePushStatus';

function errorMessage(err: unknown): string {
  if (isApiError(err)) return toUserMessage(err);
  return err instanceof Error ? `推送设置失败：${err.message}` : '推送设置失败';
}

export interface UsePushSubscription {
  status: PushStatus | undefined;
  enable: () => void;
  disable: () => void;
  sendTest: () => void;
  isWorking: boolean;
}

/** 开启 / 关闭推送、发送测试推送。 */
export function usePushSubscription(): UsePushSubscription {
  const status = usePushStatus();
  const queryClient = useQueryClient();
  const invalidateDevices = (): Promise<void> =>
    queryClient.invalidateQueries({ queryKey: ['push', 'devices'] });

  const enable = useMutation({
    mutationFn: enablePush,
    onSuccess: async (next) => {
      await invalidateDevices();
      if (next === 'subscribed') showToast('推送已开启');
    },
    onError: (err) => showToast(errorMessage(err), 'error'),
  });
  const disable = useMutation({
    mutationFn: disablePush,
    onSuccess: async () => {
      await invalidateDevices();
      showToast('推送已关闭');
    },
    onError: (err) => showToast(errorMessage(err), 'error'),
  });
  const test = useMutation({
    mutationFn: () => sendTestPush(storedSubscriptionId()),
    onSuccess: (outcome) => {
      if (outcome.delivered > 0) showToast('测试推送已发送，请留意通知');
      else showToast(`发送失败：${outcome.errors[0] ?? '没有可用的推送设备'}`, 'error');
    },
    onError: (err) => showToast(toUserMessage(err), 'error'),
  });

  return {
    status,
    // 直接在点击处理函数里调用：enablePush 的第一步就是请求通知权限
    enable: () => enable.mutate(),
    disable: () => disable.mutate(),
    sendTest: () => test.mutate(),
    isWorking: enable.isPending || disable.isPending || test.isPending,
  };
}
