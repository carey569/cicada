import Foundation

/// 服务器接口的错误：统一响应体 `code != "OK"`、HTTP 出错，或者根本没连上。
///
/// 服务器的错误码在各领域的 `errors.py` 登记；客户端自己产生的只有 ``APIErrorCode/networkError`` 和
/// ``APIErrorCode/timeout``。给用户看的中文提示用 `CicadaAdapters` 的 `ErrorMessages`。
public struct APIError: Error, Sendable, Equatable, CustomStringConvertible {
    /// 错误码，如 `RECORD_NOT_FOUND`、`NETWORK_ERROR`。
    public let code: String
    /// 服务器给的说明（给人看，但界面上用错误码对应的提示）。
    public let message: String
    /// HTTP 状态码；没收到响应（网络错误、超时）时为 0。
    public let httpStatus: Int
    /// 请求 ID，排查问题时用。
    public let requestId: String?
    /// 多少秒后再试（`LOGIN_THROTTLED` 等带 `Retry-After` 的错误）。
    public let retryAfter: Int?

    /// 创建。
    public init(code: String, message: String, httpStatus: Int, requestId: String? = nil, retryAfter: Int? = nil) {
        self.code = code
        self.message = message
        self.httpStatus = httpStatus
        self.requestId = requestId
        self.retryAfter = retryAfter
    }

    /// 令牌无效、被撤销或没有权限（401，不含登录时的「密码不正确」）。会话会自动回到登录页，界面不用另外提示。
    public var isUnauthorized: Bool {
        httpStatus == 401 && code != APIErrorCode.loginFailed
    }

    /// 没连上服务器（网络错误、超时）。
    public var isNetworkError: Bool {
        code == APIErrorCode.networkError || code == APIErrorCode.timeout
    }

    /// 稍后重试可能成功：网络错误、超时、5xx（离线队列按这个退避重试）。
    public var isTransient: Bool {
        isNetworkError || httpStatus >= 500
    }

    /// 4xx：重试也不会成功。
    public var isClientError: Bool {
        (400..<500).contains(httpStatus)
    }

    public var description: String {
        var text = "\(code)（HTTP \(httpStatus)）：\(message)"
        if let requestId { text += "，请求编号 \(requestId)" }
        return text
    }

    /// 没有登录凭据时发出需要登录的请求。
    public static let notSignedIn = APIError(code: APIErrorCode.unauthenticated, message: "未登录", httpStatus: 401)
}

/// 用得到的错误码（完整的表见 `ErrorMessages`）。
public enum APIErrorCode {
    /// 成功。
    public static let ok = "OK"
    /// 参数不对。
    public static let invalidArgument = "INVALID_ARGUMENT"
    /// 未登录或令牌失效。
    public static let unauthenticated = "UNAUTHENTICATED"
    /// 不存在。
    public static let notFound = "NOT_FOUND"
    /// 冲突。
    public static let conflict = "CONFLICT"
    /// 系统内部错误（也用于响应格式不对）。
    public static let internalError = "INTERNAL"
    /// 服务暂时不可用（502、503、504）。
    public static let unavailable = "UNAVAILABLE"
    /// 密码不正确。
    public static let loginFailed = "LOGIN_FAILED"
    /// 登录尝试太多，带 `Retry-After`。
    public static let loginThrottled = "LOGIN_THROTTLED"
    /// 服务器还没设置密码。
    public static let passwordNotSet = "PASSWORD_NOT_SET"
    /// 客户端：网络连接失败。
    public static let networkError = "NETWORK_ERROR"
    /// 客户端：请求超时。
    public static let timeout = "TIMEOUT"
    /// 客户端：SSE 流意外中断或格式不对。
    public static let streamInterrupted = "STREAM_INTERRUPTED"
    /// 对话不存在或已删除。
    public static let conversationNotFound = "CONVERSATION_NOT_FOUND"
    /// 模型服务暂不可用。
    public static let modelUnavailable = "MODEL_UNAVAILABLE"
}
