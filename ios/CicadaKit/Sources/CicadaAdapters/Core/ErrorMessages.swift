import CicadaApplication
import Foundation

/// 错误 → 给用户看的中文提示（从网页版 `frontend/src/shared/api/errors.ts` 搬过来，两边一起维护）。
///
/// 界面用 `ErrorMessages.message(for: error)` 或 `apiError.userMessage`，不直接显示服务器的 `message`。
public enum ErrorMessages {
    /// 没登记的错误码和其它错误的提示。
    public static let fallback = "系统繁忙，请稍后重试"

    /// 错误码 → 提示。各领域补充错误码后，在这里和网页版同步登记。
    public static let table: [String: String] = [
        // 通用
        "INVALID_ARGUMENT": "输入有误，请检查后再试",
        "UNAUTHENTICATED": "登录已过期，请重新登录",
        "PERMISSION_DENIED": "没有权限执行这个操作",
        "NOT_FOUND": "内容不存在或已删除",
        "CONFLICT": "操作冲突，请刷新后再试",
        "PAYLOAD_TOO_LARGE": "内容太大，超过了上传上限",
        "RATE_LIMITED": "操作太频繁，请稍后再试",
        "INTERNAL": "系统繁忙，请稍后重试",
        "UNAVAILABLE": "服务暂时不可用，请稍后再试",
        // records
        "RECORD_NOT_FOUND": "这条记录不存在或已删除",
        "RECORD_NOT_RETRYABLE": "这条记录当前不能重试",
        "RECORD_CONTENT_IMMUTABLE": "记录原文不能修改",
        "FILE_TOO_LARGE": "文件太大（不能超过 50 MB）",
        "UNSUPPORTED_MEDIA_TYPE": "不支持这种文件格式",
        "AUDIO_TOO_LONG": "录音太长（不能超过 20 分钟）",
        "RECORD_FILE_MISSING": "原文件丢失了",
        "RECORD_PROCESSING_FAILED": "处理失败",
        "ALBUM_NOT_FOUND": "相册不存在或已解散",
        "ALBUM_PHOTO_NOT_FOUND": "这张照片已经不在相册里",
        "THUMBNAIL_UNAVAILABLE": "没有缩略图",
        // assistant
        "CONVERSATION_NOT_FOUND": "对话不存在或已删除",
        "MODEL_UNAVAILABLE": "模型服务暂时不可用，请稍后再试",
        "TURN_IN_PROGRESS": "上一个问题还在回答中",
        "TURN_NOT_FOUND": "这一轮对话不存在",
        "APPROVAL_NOT_PENDING": "这个确认已经处理过或已经过期",
        "TURN_CANCELLED": "已停止",
        "CONTEXT_TOO_LONG": "对话太长了，已经只保留最近几轮，请重新发送",
        // reminders / notifications
        "REMINDER_NOT_FOUND": "提醒不存在或已删除",
        "REMINDER_IN_PAST": "这个时间已经过了",
        "REMINDER_INVALID_RRULE": "重复规则无效",
        "REMINDER_NOT_ACTIVE": "这个提醒已经完成或取消",
        "PUSH_SUBSCRIPTION_NOT_FOUND": "推送订阅已失效，请重新开启",
        "PUSH_NOT_CONFIGURED": "服务器还没有配置推送",
        // identity
        "LOGIN_FAILED": "密码不正确",
        "LOGIN_THROTTLED": "尝试次数太多，请稍后再试",
        "PASSWORD_NOT_SET": "还没有设置密码，请在服务器上运行 cicada set-password",
        "DEVICE_NOT_FOUND": "这台设备已经撤销过了",
        "CSRF_CHECK_FAILED": "请求校验失败，请刷新页面",
        // memory / evolution
        "MEMORY_NOT_FOUND": "这条记忆不存在或已删除",
        "MEMORY_NOT_ACTIVE": "这条记忆当前状态不能执行该操作",
        "PROFILE_SECTION_NOT_FOUND": "画像章节不存在",
        "PROFILE_VERSION_CONFLICT": "画像已被更新，请刷新后再编辑",
        "FEEDBACK_TARGET_NOT_FOUND": "反馈对象不存在",
        "GUIDELINE_NOT_FOUND": "这条准则不存在",
        "GUIDELINE_LIMIT_EXCEEDED": "生效中的准则已达上限（30 条），请先停用不再需要的准则",
        "EVOLUTION_NOT_FOUND": "这条进化日志不存在",
        "EVOLUTION_NOT_ROLLBACKABLE": "这条记录不能回滚",
        "EVOLUTION_ROLLBACK_CONFLICT": "同一对象之后还有更新的变更，请先回滚最新的那条",
        "EVOLUTION_NOT_PROPOSED": "这条记录不是待确认提议",
        // 客户端
        "NETWORK_ERROR": "网络连接失败",
        "TIMEOUT": "请求超时，请重试",
        "STREAM_INTERRUPTED": "连接中断",
        "ABORTED": "已取消",
    ]

    /// 任意错误 → 提示。
    public static func message(for error: any Error) -> String {
        switch error {
        case let apiError as APIError:
            return message(for: apiError)
        case is CancellationError:
            return table["ABORTED"] ?? fallback
        case SessionError.invalidServer:
            return "服务器地址不对，要以 https:// 开头"
        default:
            return fallback
        }
    }

    /// 接口错误 → 提示：登记过的用登记的；`LOGIN_THROTTLED` 带等待时间；没登记的带上请求编号，方便排查。
    public static func message(for error: APIError) -> String {
        if error.code == APIErrorCode.loginThrottled, let seconds = error.retryAfter, seconds > 0 {
            return "尝试次数太多，请 \(waitDescription(seconds: seconds))后再试"
        }
        if let known = table[error.code] {
            return known
        }
        guard let requestId = error.requestId, !requestId.isEmpty else { return fallback }
        return "\(fallback)（请求编号：\(requestId)）"
    }

    /// 界面上要不要提示这个错误：取消的、401（会话已经回到登录页）都不提示。
    public static func shouldPresent(_ error: any Error) -> Bool {
        if error is CancellationError { return false }
        if let apiError = error as? APIError, apiError.isUnauthorized { return false }
        return true
    }

    /// 等待时间：不到 1 分钟写秒，否则向上取整到分钟。
    static func waitDescription(seconds: Int) -> String {
        if seconds < 60 { return "\(seconds) 秒" }
        return "\((seconds + 59) / 60) 分钟"
    }
}

extension APIError {
    /// 给用户看的中文提示。
    public var userMessage: String { ErrorMessages.message(for: self) }
}
