import { z } from 'zod';

/*
 * Web Push 载荷（共用约定第 7 节）。Service Worker 用它校验收到的推送；不合法时显示通用文案。
 */

const actionSchema = z.object({ action: z.string(), title: z.string() });

const pushPayloadSchema = z.object({
  title: z.string(),
  body: z.string().optional().default(''),
  url: z.string().optional().default('/'),
  tag: z.string().optional(),
  data: z
    .object({
      kind: z.string().optional(),
      reminderId: z.string().optional(),
      fireId: z.string().optional(),
    })
    .loose()
    .optional()
    .default({}),
  actions: z.array(actionSchema).optional().default([]),
});

export interface PushPayload {
  title: string;
  body: string;
  url: string;
  tag: string | undefined;
  data: { kind?: string; reminderId?: string; fireId?: string };
  actions: Array<{ action: string; title: string }>;
}

const FALLBACK: PushPayload = {
  title: 'Cicada',
  body: '你有一条新通知',
  url: '/',
  tag: undefined,
  data: {},
  actions: [],
};

/** 只接受站内路径，防止推送载荷把用户带到别的网站。 */
export function sanitizeInternalPath(path: string | undefined, fallback = '/'): string {
  if (path === undefined || !path.startsWith('/') || path.startsWith('//') || path.includes('\\')) {
    return fallback;
  }
  return path;
}

/** 解析推送文本；不是合法 JSON 或不符合约定时返回通用文案。 */
export function parsePushPayload(text: string | undefined): PushPayload {
  if (text === undefined || text === '') return FALLBACK;
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    return FALLBACK;
  }
  const result = pushPayloadSchema.safeParse(raw);
  if (!result.success) return FALLBACK;
  const payload = result.data;
  return {
    title: payload.title,
    body: payload.body,
    url: sanitizeInternalPath(payload.url),
    tag: payload.tag,
    data: {
      kind: payload.data.kind,
      reminderId: payload.data.reminderId,
      fireId: payload.data.fireId,
    },
    actions: payload.actions,
  };
}
