import { ERROR_MESSAGES } from '../../../shared/api/errors';
import type { AnswerStatus, ChatTurn, DisplayTurn, PendingTurn, TurnStatus } from '../model';

const SERVER_STATUS: Readonly<Record<TurnStatus, AnswerStatus>> = {
  running: 'running',
  completed: 'done',
  failed: 'error',
  cancelled: 'stopped',
};

function fromServer(turn: ChatTurn): DisplayTurn {
  return {
    key: turn.id,
    turnId: turn.id,
    userText: turn.userText,
    text: turn.answer,
    status: SERVER_STATUS[turn.status],
    thinking: false,
    // 会话日志里的工具调用和思考内容不展示
    tools: [],
    approvals: turn.pendingApprovals,
    citations: turn.citations,
    reminders: turn.reminders,
    error:
      turn.error === undefined
        ? undefined
        : { code: turn.error.code, message: ERROR_MESSAGES[turn.error.code] ?? turn.error.message },
    isLocal: false,
  };
}

function fromPending(pending: PendingTurn): DisplayTurn {
  const answer = pending.answer;
  return {
    // 用本地 id 作 key：收到 turn 事件后不重新挂载这一轮
    key: pending.localId,
    turnId: answer.turnId,
    userText: pending.userText,
    text: answer.text,
    status: answer.status,
    thinking: answer.thinking,
    tools: answer.tools,
    approvals: answer.approvals,
    citations: answer.citations,
    reminders: answer.reminders,
    error: answer.error,
    isLocal: true,
  };
}

/**
 * 合并服务端轮次和本地正在生成的一轮：
 * - 服务端已有同一 turnId 且已结束（完成 / 失败）时，以服务端会话日志为准；
 * - 服务端那一轮还在 running（流式中途刷新），或被停止且没有保存文字时，显示本地内容；
 * - 轮次按 id 去重（分页边界移动时可能重复）。
 */
export function toDisplayTurns(
  serverTurns: readonly ChatTurn[],
  pending: PendingTurn | undefined,
): DisplayTurn[] {
  const seen = new Set<string>();
  const unique = serverTurns.filter((turn) => {
    if (seen.has(turn.id)) return false;
    seen.add(turn.id);
    return true;
  });
  if (!pending) return unique.map(fromServer);
  const turnId = pending.answer.turnId;
  const match = turnId === undefined ? undefined : unique.find((turn) => turn.id === turnId);
  const preferLocal =
    match !== undefined &&
    (match.status === 'running' ||
      (match.status === 'cancelled' && match.answer === '' && pending.answer.text !== ''));
  if (match === undefined) return [...unique.map(fromServer), fromPending(pending)];
  return unique.map((turn) =>
    turn.id === turnId && preferLocal ? fromPending(pending) : fromServer(turn),
  );
}
