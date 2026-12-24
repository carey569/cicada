import { CLIENT_ERROR, isApiError } from './api-error';

export { errorCode, isAbortError, isApiError } from './api-error';

/**
 * 错误码 → 用户提示。各领域文档补充错误码后，在这里同步登记。
 * 组件通过 toUserMessage() 取提示，不直接 import 请求层。
 */
export const ERROR_MESSAGES: Readonly<Record<string, string>> = {
  // 通用
  INVALID_ARGUMENT: '输入有误，请检查后再试',
  UNAUTHENTICATED: '登录已过期，请重新登录',
  PERMISSION_DENIED: '没有权限执行这个操作',
  NOT_FOUND: '内容不存在或已删除',
  CONFLICT: '操作冲突，请刷新后再试',
  PAYLOAD_TOO_LARGE: '内容太大，超过了上传上限',
  RATE_LIMITED: '操作太频繁，请稍后再试',
  INTERNAL: '系统繁忙，请稍后重试',
  UNAVAILABLE: '服务暂时不可用，请稍后再试',
  // records
  RECORD_NOT_FOUND: '这条记录不存在或已删除',
  RECORD_NOT_RETRYABLE: '这条记录当前不能重试',
  RECORD_CONTENT_IMMUTABLE: '记录原文不能修改',
  FILE_TOO_LARGE: '文件太大（不能超过 50 MB）',
  UNSUPPORTED_MEDIA_TYPE: '不支持这种文件格式',
  AUDIO_TOO_LONG: '录音太长（不能超过 20 分钟）',
  RECORD_FILE_MISSING: '原文件丢失了',
  RECORD_PROCESSING_FAILED: '处理失败',
  ALBUM_NOT_FOUND: '相册不存在或已解散',
  ALBUM_PHOTO_NOT_FOUND: '这张照片已经不在相册里',
  THUMBNAIL_UNAVAILABLE: '没有缩略图',
  // assistant
  CONVERSATION_NOT_FOUND: '对话不存在或已删除',
  MODEL_UNAVAILABLE: '模型服务暂时不可用，请稍后再试',
  TURN_IN_PROGRESS: '上一个问题还在回答中',
  TURN_NOT_FOUND: '这一轮对话不存在',
  APPROVAL_NOT_PENDING: '这个确认已经处理过或已经过期',
  TURN_CANCELLED: '已停止',
  CONTEXT_TOO_LONG: '对话太长了，已经只保留最近几轮，请重新发送',
  // reminders / notifications
  REMINDER_NOT_FOUND: '提醒不存在或已删除',
  REMINDER_IN_PAST: '这个时间已经过了',
  REMINDER_INVALID_RRULE: '重复规则无效',
  REMINDER_NOT_ACTIVE: '这个提醒已经完成或取消',
  PUSH_SUBSCRIPTION_NOT_FOUND: '推送订阅已失效，请重新开启',
  PUSH_NOT_CONFIGURED: '服务器还没有配置推送',
  // identity
  LOGIN_FAILED: '密码不正确',
  LOGIN_THROTTLED: '尝试次数太多，请稍后再试',
  PASSWORD_NOT_SET: '还没有设置密码，请在服务器上运行 cicada set-password',
  DEVICE_NOT_FOUND: '这台设备已经撤销过了',
  CSRF_CHECK_FAILED: '请求校验失败，请刷新页面',
  // memory / evolution
  MEMORY_NOT_FOUND: '这条记忆不存在或已删除',
  MEMORY_NOT_ACTIVE: '这条记忆当前状态不能执行该操作',
  PROFILE_SECTION_NOT_FOUND: '画像章节不存在',
  PROFILE_VERSION_CONFLICT: '画像已被更新，请刷新后再编辑',
  FEEDBACK_TARGET_NOT_FOUND: '反馈对象不存在',
  GUIDELINE_NOT_FOUND: '这条准则不存在',
  GUIDELINE_LIMIT_EXCEEDED: '生效中的准则已达上限（30 条），请先停用不再需要的准则',
  EVOLUTION_NOT_FOUND: '这条进化日志不存在',
  EVOLUTION_NOT_ROLLBACKABLE: '这条记录不能回滚',
  EVOLUTION_ROLLBACK_CONFLICT: '同一对象之后还有更新的变更，请先回滚最新的那条',
  EVOLUTION_NOT_PROPOSED: '这条记录不是待确认提议',
  // 客户端
  [CLIENT_ERROR.NETWORK_ERROR]: '网络连接失败',
  [CLIENT_ERROR.TIMEOUT]: '请求超时，请重试',
  [CLIENT_ERROR.STREAM_INTERRUPTED]: '连接中断',
  [CLIENT_ERROR.ABORTED]: '已取消',
};

const FALLBACK = '系统繁忙，请稍后重试';

/** 把任意错误转成给用户看的提示；未登记的错误码带上请求编号，方便排查。 */
export function toUserMessage(err: unknown): string {
  if (isApiError(err)) {
    const known = ERROR_MESSAGES[err.code];
    if (known !== undefined) return known;
    return err.requestId === undefined ? FALLBACK : `${FALLBACK}（请求编号：${err.requestId}）`;
  }
  return FALLBACK;
}

/** 错误的请求编号（只有服务端返回的错误才有）。 */
export function errorRequestId(err: unknown): string | undefined {
  return isApiError(err) ? err.requestId : undefined;
}

/** 4xx 错误重试也不会成功（查询库用它决定是否重试）。 */
export function isClientSideError(err: unknown): boolean {
  return isApiError(err) && err.status >= 400 && err.status < 500;
}
