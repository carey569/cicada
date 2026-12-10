import type { AnswerError, ChatEvent, PendingAnswer, PendingTurn } from '../model';

export interface ChatState {
  pending: PendingTurn | undefined;
}

export type ChatAction =
  | { type: 'start'; localId: string; userText: string }
  | { type: 'text'; delta: string }
  | { type: 'event'; event: ChatEvent }
  | { type: 'finish'; status: 'done' | 'stopped' }
  | { type: 'fail'; error: AnswerError }
  | { type: 'reset' };

export const initialChatState: ChatState = { pending: undefined };

function emptyAnswer(): PendingAnswer {
  return {
    turnId: undefined,
    text: '',
    thinking: false,
    tools: [],
    approvals: [],
    citations: [],
    reminders: [],
    status: 'streaming',
    error: undefined,
  };
}

function applyEvent(answer: PendingAnswer, event: ChatEvent): PendingAnswer {
  switch (event.type) {
    case 'turn':
      return { ...answer, turnId: event.turnId };
    case 'thinking':
      return { ...answer, thinking: true };
    case 'text':
      return { ...answer, text: answer.text + event.delta, thinking: false };
    case 'tool_start':
      return {
        ...answer,
        tools: [
          ...answer.tools,
          { callId: event.callId, name: event.name, label: event.label, ok: undefined },
        ],
      };
    case 'tool_end':
      return {
        ...answer,
        tools: answer.tools.map((tool) =>
          tool.callId === event.callId ? { ...tool, ok: event.ok } : tool,
        ),
      };
    case 'approval': {
      const { type: _type, ...approval } = event;
      return {
        ...answer,
        approvals: [
          ...answer.approvals.filter((a) => a.callId !== approval.callId),
          { ...approval, outcome: 'pending' },
        ],
      };
    }
    case 'approval_end':
      return {
        ...answer,
        approvals: answer.approvals.map((a) =>
          a.callId === event.callId ? { ...a, outcome: event.outcome } : a,
        ),
      };
    case 'citation': {
      if (answer.citations.some((c) => c.recordId === event.recordId)) return answer;
      const { type: _type, ...citation } = event;
      return { ...answer, citations: [...answer.citations, citation] };
    }
    case 'reminder': {
      const { type: _type, ...reminder } = event;
      return {
        ...answer,
        reminders: [
          ...answer.reminders.filter((r) => r.reminderId !== reminder.reminderId),
          reminder,
        ],
      };
    }
    case 'done':
      return { ...answer, thinking: false, status: 'done' };
    default:
      return answer;
  }
}

/** 一轮回答的状态。停止、出错、完成之后到达的事件一律忽略。 */
export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  if (action.type === 'start') {
    return {
      pending: { localId: action.localId, userText: action.userText, answer: emptyAnswer() },
    };
  }
  if (action.type === 'reset') return initialChatState;
  const pending = state.pending;
  if (!pending) return state;
  const answer = pending.answer;
  switch (action.type) {
    case 'text':
      if (answer.status !== 'streaming') return state;
      return {
        pending: { ...pending, answer: applyEvent(answer, { type: 'text', delta: action.delta }) },
      };
    case 'event':
      if (answer.status !== 'streaming' && action.event.type !== 'turn') return state;
      return { pending: { ...pending, answer: applyEvent(answer, action.event) } };
    case 'finish':
      if (answer.status !== 'streaming') return state;
      return {
        pending: { ...pending, answer: { ...answer, thinking: false, status: action.status } },
      };
    case 'fail':
      if (answer.status !== 'streaming') return state;
      return {
        pending: {
          ...pending,
          answer: { ...answer, thinking: false, status: 'error', error: action.error },
        },
      };
    default:
      return state;
  }
}
