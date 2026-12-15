import CicadaApplication
import Foundation

/// 服务器统一响应体 `{code, message, data, requestId}`。
struct Envelope<Payload: Decodable>: Decodable {
    let code: String
    let message: String?
    let data: Payload?
    let requestId: String?
}

/// 只读统一响应体的头（错误响应，或判断成功与否）。`data` 只取错误详情里用得到的字段。
struct ErrorEnvelope: Decodable {
    /// 错误详情里用得到的字段。
    struct Details: Decodable {
        let retryAfterSeconds: Int?
    }

    let code: String
    let message: String?
    let requestId: String?
    let details: Details?

    private enum CodingKeys: String, CodingKey {
        case code, message, requestId, data
    }

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        code = try container.decode(String.self, forKey: .code)
        message = container.lenient(String.self, forKey: .message)
        requestId = container.lenient(String.self, forKey: .requestId)
        details = container.lenient(Details.self, forKey: .data)
    }
}

/// 请求头（和后端约定一致）。
public enum APIHeader {
    /// CSRF：所有非 GET 请求都带 `X-Cicada-Csrf: 1`。
    public static let csrf = "X-Cicada-Csrf"
    /// 新建类请求的幂等键（UUID），重试时沿用同一个。
    public static let idempotencyKey = "Idempotency-Key"
    /// 服务器按幂等键重放了之前的结果时返回 `Idempotent-Replayed: true`。
    public static let idempotentReplayed = "Idempotent-Replayed"
    /// 限流时多少秒后再试。
    public static let retryAfter = "Retry-After"
    /// 设备令牌。
    public static let authorization = "Authorization"
}

extension APIError {
    /// 响应不是约定的格式。
    static func invalidResponse(status: Int, requestId: String? = nil) -> APIError {
        APIError(code: APIErrorCode.internalError, message: "响应格式错误", httpStatus: status, requestId: requestId)
    }

    /// 没有统一响应体时（反向代理的错误页等）按 HTTP 状态构造错误码（和网页版一致）。
    static func code(forStatus status: Int) -> String {
        switch status {
        case 400: APIErrorCode.invalidArgument
        case 401: APIErrorCode.unauthenticated
        case 403: "PERMISSION_DENIED"
        case 404: APIErrorCode.notFound
        case 409: APIErrorCode.conflict
        case 413: "PAYLOAD_TOO_LARGE"
        case 429: "RATE_LIMITED"
        case 502, 503, 504: APIErrorCode.unavailable
        default: APIErrorCode.internalError
        }
    }
}
