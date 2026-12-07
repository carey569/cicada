export interface Citation {
  recordId: string;
  kind: string;
  title: string;
  snippet: string;
  createdAt: Date;
}

export interface ChatReminder {
  reminderId: string;
  title: string;
  nextFireAt: Date | undefined;
  rrule: string | undefined;
}

export interface ToolStatus {
  callId: string;
  name: string;
  label: string;
  /** undefined 表示还在执行 */
  ok: boolean | undefined;
}

export type TurnStatus = 'running' | 'completed' | 'failed' | 'cancelled';

/** 会话日志里的一轮（服务端的展示用投影：用户消息、助手最终文字、该轮的引用和提醒） */
export interface ChatTurn {
  id: string;
  status: TurnStatus;
  userText: string;
  answer: string;
  citations: Citation[];
  reminders: ChatReminder[];
  error: { code: string; message: string } | undefined;
  startedAt: Date;
}

export interface ConversationSummary {
  id: string;
  title: string;
  lastTurnAt: Date | undefined;
  preview: string | undefined;
  turnCount: number;
}

export interface ConversationDetail {
  id: string;
  title: string;
  turns: ChatTurn[];
  hasMoreTurns: boolean;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
}

/** 对话流事件（共用约定第 6 节）；error 事件由 shared/api/stream.ts 转成 ApiError 抛出 */
export type ChatEvent =
  | { type: 'turn'; conversationId: string; turnId: string }
  | { type: 'thinking' }
  | { type: 'text'; delta: string }
  | { type: 'tool_start'; callId: string; name: string; label: string }
  | { type: 'tool_end'; callId: string; name: string; ok: boolean }
  | ({ type: 'citation' } & Citation)
  | ({ type: 'reminder' } & ChatReminder)
  | {
      type: 'done';
      messageId: string | null;
      usage: { inputTokens: number; cacheHitTokens: number; outputTokens: number };
    };

export type AnswerStatus = 'streaming' | 'running' | 'done' | 'stopped' | 'error';

export interface AnswerError {
  code: string;
  message: string;
  requestId?: string | undefined;
}

/** 正在生成（或刚生成完、服务端数据还没回来）的回答 */
export interface PendingAnswer {
  turnId: string | undefined;
  text: string;
  thinking: boolean;
  tools: ToolStatus[];
  /** 按 recordId 去重，保持到达顺序 */
  citations: Citation[];
  reminders: ChatReminder[];
  status: 'streaming' | 'done' | 'stopped' | 'error';
  error: AnswerError | undefined;
}

export interface PendingTurn {
  localId: string;
  userText: string;
  answer: PendingAnswer;
}

/** 渲染用的一轮：服务端的轮次或本地正在生成的轮次统一成这个形状 */
export interface DisplayTurn {
  key: string;
  userText: string;
  text: string;
  status: AnswerStatus;
  thinking: boolean;
  tools: ToolStatus[];
  citations: Citation[];
  reminders: ChatReminder[];
  error: AnswerError | undefined;
  /** 本地刚生成完的回答，done 之后播报一次 */
  isLocal: boolean;
}
