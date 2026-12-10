import { z } from 'zod';
import { ApiError } from '../../shared/api/api-error';
import { request } from '../../shared/api/client';
import type { components } from '../../shared/api/schema';
import { postEventStream, type SseMessage } from '../../shared/api/stream';
import type { ChatEvent, ChatTurn, ConversationDetail, ConversationSummary, Page } from './model';

type ConversationDto = components['schemas']['ConversationOut'];
type ConversationListPageDto = components['schemas']['Page_ConversationItemOut_'];
type ConversationDetailDto = components['schemas']['ConversationDetailOut'];
type TurnDto = components['schemas']['TurnOut'];
type TurnPageDto = components['schemas']['Page_TurnOut_'];
type CancelTurnDto = components['schemas']['CancelTurnOut'];
type SendMessageRequest = components['schemas']['SendMessageIn'];
type ResolveApprovalRequest = components['schemas']['ResolveApprovalIn'];
type ResolveApprovalDto = components['schemas']['ResolveApprovalOut'];

const UNTITLED = '新对话';
export const CONVERSATION_PAGE_SIZE = 20;
export const TURN_PAGE_SIZE = 30;

function conversationUrl(id: string, suffix = ''): string {
  return `/api/v1/conversations/${encodeURIComponent(id)}${suffix}`;
}

function toTurn(dto: TurnDto): ChatTurn {
  return {
    id: dto.id,
    status: dto.status,
    userText: dto.userText,
    answer: dto.answer,
    citations: dto.citations.map((c) => ({ ...c, createdAt: new Date(c.createdAt) })),
    reminders: dto.reminders.map((r) => ({
      reminderId: r.reminderId,
      title: r.title,
      nextFireAt: r.nextFireAt === null ? undefined : new Date(r.nextFireAt),
      rrule: r.rrule ?? undefined,
    })),
    error: dto.error ?? undefined,
    startedAt: new Date(dto.startedAt),
    pendingApprovals: (dto.pendingApprovals ?? []).map((a) => ({ ...a, outcome: 'pending' })),
  };
}

function byStartedAt(a: ChatTurn, b: ChatTurn): number {
  return a.startedAt.getTime() - b.startedAt.getTime();
}

/** POST /api/v1/conversations：新建会话 */
export async function createConversation(): Promise<{ id: string }> {
  const dto = await request<ConversationDto>('/api/v1/conversations', { method: 'POST', body: {} });
  return { id: dto.id };
}

/** GET /api/v1/conversations：会话列表，按最后一轮时间倒序 */
export async function fetchConversations(
  page: number,
  signal?: AbortSignal,
): Promise<Page<ConversationSummary>> {
  const dto = await request<ConversationListPageDto>('/api/v1/conversations', {
    query: { page, pageSize: CONVERSATION_PAGE_SIZE },
    signal,
  });
  return {
    items: dto.items.map((item) => ({
      id: item.id,
      title: item.title ?? UNTITLED,
      lastTurnAt: item.lastTurnAt === null ? undefined : new Date(item.lastTurnAt),
      preview: item.preview ?? undefined,
      turnCount: item.turnCount,
    })),
    total: dto.total,
    page: dto.page,
    pageSize: dto.pageSize,
  };
}

/** GET /api/v1/conversations/{conversation_id}：会话详情，含最近 30 轮 */
export async function fetchConversation(
  id: string,
  signal?: AbortSignal,
): Promise<ConversationDetail> {
  const dto = await request<ConversationDetailDto>(conversationUrl(id), { signal });
  return {
    id: dto.id,
    title: dto.title ?? UNTITLED,
    turns: dto.turns.map(toTurn).sort(byStartedAt),
    hasMoreTurns: dto.hasMoreTurns,
  };
}

/** GET /api/v1/conversations/{conversation_id}/turns：更早的轮次，第 1 页是最新的 */
export async function fetchConversationTurns(
  id: string,
  page: number,
  signal?: AbortSignal,
): Promise<Page<ChatTurn>> {
  const dto = await request<TurnPageDto>(conversationUrl(id, '/turns'), {
    query: { page, pageSize: TURN_PAGE_SIZE },
    signal,
  });
  return {
    items: dto.items.map(toTurn).sort(byStartedAt),
    total: dto.total,
    page: dto.page,
    pageSize: dto.pageSize,
  };
}

/**
 * POST /api/v1/conversations/{conversation_id}/turns/{turn_id}/cancel：停止生成。
 * 这一轮已经结束时也返回 200 和它当前的状态。
 */
export async function cancelTurn(
  conversationId: string,
  turnId: string,
): Promise<{ turnId: string; status: CancelTurnDto['status'] }> {
  const dto = await request<CancelTurnDto>(
    conversationUrl(conversationId, `/turns/${encodeURIComponent(turnId)}/cancel`),
    { method: 'POST' },
  );
  return { turnId: dto.turnId, status: dto.status };
}

/**
 * POST /api/v1/conversations/{conversation_id}/turns/{turn_id}/approvals/{call_id}：
 * 回应一条确认（允许 / 不允许）。已经处理过或过期时是 409 APPROVAL_NOT_PENDING。
 */
export async function resolveApproval(
  conversationId: string,
  turnId: string,
  callId: string,
  allow: boolean,
): Promise<'allowed' | 'denied'> {
  const body: ResolveApprovalRequest = { allow };
  const dto = await request<ResolveApprovalDto>(
    conversationUrl(
      conversationId,
      `/turns/${encodeURIComponent(turnId)}/approvals/${encodeURIComponent(callId)}`,
    ),
    { method: 'POST', body },
  );
  return dto.outcome;
}

// ---------- SSE 事件 ----------

const turnData = z.object({ conversationId: z.string(), turnId: z.string() });
const textData = z.object({ delta: z.string() });
const toolStartData = z.object({ callId: z.string(), name: z.string(), label: z.string() });
const toolEndData = z.object({ callId: z.string(), name: z.string(), ok: z.boolean() });
const approvalData = z.object({
  callId: z.string(),
  name: z.string(),
  question: z.string(),
  content: z.string(),
  items: z.array(z.object({ text: z.string(), kind: z.string() })),
  note: z.string(),
  timeoutSeconds: z.number(),
});
const approvalEndData = z.object({
  callId: z.string(),
  outcome: z.enum(['allowed', 'denied', 'expired']),
});
const citationData = z.object({
  recordId: z.string(),
  kind: z.string(),
  title: z.string(),
  snippet: z.string(),
  createdAt: z.string(),
});
const reminderData = z.object({
  reminderId: z.string(),
  title: z.string(),
  nextFireAt: z.string().nullish(),
  rrule: z.string().nullish(),
});
const doneData = z.object({
  // 这一轮没有生成助手消息时为 null
  messageId: z.string().nullable(),
  usage: z.object({
    inputTokens: z.number(),
    cacheHitTokens: z.number(),
    outputTokens: z.number(),
  }),
});

function parse<T>(schema: z.ZodType<T>, data: unknown): T {
  const result = schema.safeParse(data);
  if (!result.success) throw new ApiError('INTERNAL', '回答的数据格式不正确', 200);
  return result.data;
}

/**
 * 把 SSE 消息转成带类型的对话事件：按事件名校验 data，缺字段时抛错；
 * 未知事件名返回 undefined（向前兼容）。
 */
export function parseChatEvent(message: SseMessage): ChatEvent | undefined {
  switch (message.event) {
    case 'turn':
      return { type: 'turn', ...parse(turnData, message.data) };
    case 'thinking':
      return { type: 'thinking' };
    case 'text':
      return { type: 'text', ...parse(textData, message.data) };
    case 'tool_start':
      return { type: 'tool_start', ...parse(toolStartData, message.data) };
    case 'tool_end':
      return { type: 'tool_end', ...parse(toolEndData, message.data) };
    case 'approval':
      return { type: 'approval', ...parse(approvalData, message.data) };
    case 'approval_end':
      return { type: 'approval_end', ...parse(approvalEndData, message.data) };
    case 'citation': {
      const data = parse(citationData, message.data);
      return { type: 'citation', ...data, createdAt: new Date(data.createdAt) };
    }
    case 'reminder': {
      const data = parse(reminderData, message.data);
      return {
        type: 'reminder',
        reminderId: data.reminderId,
        title: data.title,
        nextFireAt:
          data.nextFireAt === null || data.nextFireAt === undefined
            ? undefined
            : new Date(data.nextFireAt),
        rrule: data.rrule ?? undefined,
      };
    }
    case 'done':
      return { type: 'done', ...parse(doneData, message.data) };
    default:
      return undefined;
  }
}

/**
 * POST /api/v1/conversations/{conversation_id}/messages，逐个产出对话事件。
 * 服务端的 error 事件以 ApiError 抛出；流正常结束却没有收到 done 时抛 STREAM_INTERRUPTED。
 */
export async function* sendMessage(
  conversationId: string,
  text: string,
  signal: AbortSignal,
  idempotencyKey?: string,
): AsyncGenerator<ChatEvent, void, undefined> {
  const body: SendMessageRequest = { text };
  let finished = false;
  for await (const message of postEventStream(
    conversationUrl(conversationId, '/messages'),
    body,
    signal,
    {
      idempotencyKey,
    },
  )) {
    const event = parseChatEvent(message);
    if (!event) continue;
    if (event.type === 'done') finished = true;
    yield event;
  }
  if (!finished) throw new ApiError('STREAM_INTERRUPTED', '连接中断', 200);
}
