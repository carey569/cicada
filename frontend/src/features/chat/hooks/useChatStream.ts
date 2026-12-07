import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useReducer, useRef } from 'react';
import { useNavigate } from 'react-router';
import { ApiError } from '../../../shared/api/api-error';
import { errorCode, isAbortError, isApiError, toUserMessage } from '../../../shared/api/errors';
import { setBusy } from '../../../shared/lib/busy';
import { newId } from '../../../shared/lib/uuid';
import { cancelTurn, createConversation, sendMessage } from '../api';
import { chatReducer, initialChatState } from '../lib/chat-reducer';
import type { AnswerError, PendingTurn } from '../model';

/** 点「停止」时还没收到 turn 事件，最多再等这么久拿 turnId，然后直接断开 */
const STOP_WAIT_MS = 5000;

interface StreamRun {
  conversationId: string | undefined;
  controller: AbortController;
  turnId: string | undefined;
  cancelRequested: boolean;
  textBuffer: string;
  frame: number | undefined;
  stopTimer: ReturnType<typeof setTimeout> | undefined;
}

export interface UseChatStream {
  pending: PendingTurn | undefined;
  isStreaming: boolean;
  /** 发送一条消息；新对话时先创建会话并把地址换成 /chat/:id */
  send: (text: string) => Promise<void>;
  /** 停止生成：通知服务端取消这一轮，并断开流；已收到的文字保留 */
  stop: () => void;
}

function scheduleFrame(callback: () => void): number {
  if (typeof requestAnimationFrame === 'function') return requestAnimationFrame(callback);
  return window.setTimeout(callback, 16);
}

function cancelFrame(handle: number): void {
  if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(handle);
  else window.clearTimeout(handle);
}

function toAnswerError(err: unknown): AnswerError {
  return {
    code: errorCode(err) ?? 'INTERNAL',
    message: toUserMessage(err),
    requestId: isApiError(err) ? err.requestId : undefined,
  };
}

function disconnect(run: StreamRun): void {
  if (run.stopTimer !== undefined) clearTimeout(run.stopTimer);
  if (run.frame !== undefined) cancelFrame(run.frame);
  run.controller.abort();
}

/**
 * 对话的流式回答。文字增量很密，按帧合并后再更新状态，避免每个字都重新渲染。
 * 切换会话或离开页面时只断开连接，服务端会在后台把这一轮跑完（问答 agent §7.2），
 * 回来时从会话详情看到完整回答；只有点「停止」才取消这一轮。
 */
export function useChatStream(conversationId: string | undefined): UseChatStream {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [state, dispatch] = useReducer(chatReducer, initialChatState);
  const runRef = useRef<StreamRun | undefined>(undefined);
  const activeConversationRef = useRef(conversationId);

  useEffect(() => {
    if (conversationId === activeConversationRef.current) return;
    activeConversationRef.current = conversationId;
    const run = runRef.current;
    if (run) {
      runRef.current = undefined;
      disconnect(run);
    }
    dispatch({ type: 'reset' });
  }, [conversationId]);

  useEffect(
    () => () => {
      const run = runRef.current;
      runRef.current = undefined;
      if (run) disconnect(run);
    },
    [],
  );

  const flushText = (run: StreamRun): void => {
    if (run.frame !== undefined) {
      cancelFrame(run.frame);
      run.frame = undefined;
    }
    if (run.textBuffer === '' || runRef.current !== run) return;
    const delta = run.textBuffer;
    run.textBuffer = '';
    dispatch({ type: 'text', delta });
  };

  const bufferText = (run: StreamRun, delta: string): void => {
    run.textBuffer += delta;
    if (run.frame === undefined) {
      run.frame = scheduleFrame(() => {
        run.frame = undefined;
        flushText(run);
      });
    }
  };

  const cancelRun = (run: StreamRun): void => {
    if (run.conversationId !== undefined && run.turnId !== undefined) {
      // 取消失败（例如这一轮刚好已经结束）不影响界面
      cancelTurn(run.conversationId, run.turnId).catch(() => undefined);
    }
    disconnect(run);
  };

  const invalidate = (id: string): void => {
    void queryClient.invalidateQueries({ queryKey: ['conversations', 'detail', id] });
    void queryClient.invalidateQueries({ queryKey: ['conversations', 'list'] });
  };

  const send = async (text: string): Promise<void> => {
    const userText = text.trim();
    if (userText === '' || runRef.current) return;
    const run: StreamRun = {
      conversationId: activeConversationRef.current,
      controller: new AbortController(),
      turnId: undefined,
      cancelRequested: false,
      textBuffer: '',
      frame: undefined,
      stopTimer: undefined,
    };
    runRef.current = run;
    dispatch({ type: 'start', localId: newId(), userText });
    setBusy('streaming', true);
    try {
      if (run.conversationId === undefined) {
        const conversation = await createConversation();
        run.conversationId = conversation.id;
        // 先记下当前会话，地址变化时就不会把这一轮当成「切换会话」而断开
        activeConversationRef.current = conversation.id;
        void navigate(`/chat/${encodeURIComponent(conversation.id)}`, { replace: true });
        void queryClient.invalidateQueries({ queryKey: ['conversations', 'list'] });
      }
      if (run.controller.signal.aborted) throw new ApiError('ABORTED', '已取消', 0);
      for await (const event of sendMessage(
        run.conversationId,
        userText,
        run.controller.signal,
        newId(),
      )) {
        if (runRef.current !== run) break;
        if (event.type === 'text') {
          bufferText(run, event.delta);
          continue;
        }
        flushText(run);
        if (event.type === 'turn') {
          run.turnId = event.turnId;
          if (run.cancelRequested) cancelRun(run);
        }
        if (event.type === 'reminder') {
          void queryClient.invalidateQueries({ queryKey: ['reminders'] });
        }
        dispatch({ type: 'event', event });
      }
      flushText(run);
    } catch (err) {
      flushText(run);
      if (runRef.current === run) {
        if (isAbortError(err) || run.controller.signal.aborted) {
          dispatch({ type: 'finish', status: 'stopped' });
        } else {
          dispatch({ type: 'fail', error: toAnswerError(err) });
        }
      }
    } finally {
      if (run.stopTimer !== undefined) clearTimeout(run.stopTimer);
      if (runRef.current === run) runRef.current = undefined;
      setBusy('streaming', false);
      // 以服务端会话日志为准（TURN_IN_PROGRESS、连接中断时服务端可能已经完成了这一轮）
      if (run.conversationId !== undefined) invalidate(run.conversationId);
    }
  };

  const stop = (): void => {
    const run = runRef.current;
    if (!run) return;
    flushText(run);
    dispatch({ type: 'finish', status: 'stopped' });
    if (run.turnId !== undefined) {
      cancelRun(run);
    } else {
      // 还没拿到 turnId：等 turn 事件到了再取消；超时则直接断开
      run.cancelRequested = true;
      run.stopTimer = setTimeout(() => disconnect(run), STOP_WAIT_MS);
    }
  };

  const pending = state.pending;
  return {
    pending,
    isStreaming: pending?.answer.status === 'streaming',
    send,
    stop,
  };
}
