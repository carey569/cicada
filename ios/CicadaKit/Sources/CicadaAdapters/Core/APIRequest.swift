import CicadaApplication
import Foundation

/// HTTP 方法。
public enum HTTPMethod: String, Sendable {
    case get = "GET"
    case post = "POST"
    case put = "PUT"
    case patch = "PATCH"
    case delete = "DELETE"
}

/// 请求用哪个凭据。
public enum APIAuthentication: Sendable, Equatable {
    /// 当前登录的凭据（默认）。没登录时请求直接失败（``APIError/notSignedIn``）。
    case session
    /// 指定的凭据（相册同步用引擎读到的那个）。
    case credential(Credential)
    /// 不带令牌，发到指定服务器（登录）。
    case anonymous(server: URL)
}

/// 查询参数。数组按重复的键展开（`kind=text&kind=audio`），值按 RFC 3986 严格编码（`+` 写成 `%2B`）。
public struct APIQuery: Sendable, Equatable {
    /// 一个参数。
    public struct Item: Sendable, Equatable {
        /// 名字。
        public let name: String
        /// 值。
        public let value: String
    }

    /// RFC 3986 的 unreserved 字符，其它都编码。
    private static let unreserved = CharacterSet(
        charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    )

    /// 全部参数（按加入的顺序）。
    public private(set) var items: [Item] = []

    /// 创建空的。
    public init() {}

    /// 加一个参数；nil 或空字符串不加。
    public mutating func add(_ name: String, _ value: String?) {
        guard let value, !value.isEmpty else { return }
        items.append(Item(name: name, value: value))
    }

    /// 加一个整数参数；nil 不加。
    public mutating func add(_ name: String, _ value: Int?) {
        guard let value else { return }
        items.append(Item(name: name, value: String(value)))
    }

    /// 加一个时间参数（RFC 3339，UTC）；nil 不加。
    public mutating func add(_ name: String, _ value: Date?) {
        guard let value else { return }
        items.append(Item(name: name, value: RFC3339.string(from: value, timeZone: .gmt)))
    }

    /// 同一个键加多个值（重复的键）；空字符串跳过。
    public mutating func add(_ name: String, _ values: [String]) {
        for value in values {
            add(name, value)
        }
    }

    /// 编码后的查询串（不含 `?`）；没有参数时为 nil。
    public var percentEncoded: String? {
        guard !items.isEmpty else { return nil }
        return items.map { "\(Self.encode($0.name))=\(Self.encode($0.value))" }.joined(separator: "&")
    }

    /// 按 RFC 3986 编码一个名字或值。
    public static func encode(_ text: String) -> String {
        text.addingPercentEncoding(withAllowedCharacters: unreserved) ?? text
    }
}

/// 路径工具。
public enum APIPath {
    /// 路径里的一段参数（如记录 ID）按 RFC 3986 编码：`/api/v1/records/\(APIPath.segment(id))`。
    public static func segment(_ value: String) -> String {
        APIQuery.encode(value)
    }

    /// 服务器给的文件地址统一成服务器根路径下的绝对路径（`/api/v1/records/12/file`）；给的是完整 URL 时取路径部分。
    public static func normalize(_ value: String) -> String {
        if value.hasPrefix("/") { return value }
        if let url = URLComponents(string: value), url.host != nil {
            let path = url.percentEncodedPath
            return path.hasPrefix("/") ? path : "/" + path
        }
        return "/" + value
    }
}

/// 一个接口请求。
///
/// `path` 是服务器根路径下、已经编码好的绝对路径，和网页版一致，如 `/api/v1/records`；
/// 路径里的参数用 ``APIPath/segment(_:)`` 编码。
public struct APIRequest: Sendable {
    /// 普通 JSON 请求的超时（秒）。
    public static let defaultTimeout: TimeInterval = 15

    /// 方法。
    public var method: HTTPMethod
    /// 路径，如 `/api/v1/records/12`。
    public var path: String
    /// 查询参数。
    public var query: APIQuery
    /// 请求体。
    public var body: Data?
    /// 请求体的类型；有请求体时默认 `application/json`。
    public var contentType: String?
    /// 幂等键（新建记录时带 UUID，重试时沿用同一个）。
    public var idempotencyKey: String?
    /// 超时（秒）。
    public var timeout: TimeInterval
    /// 用哪个凭据。
    public var authentication: APIAuthentication
    /// 缓存策略（图片用 `.returnCacheDataElseLoad`）。
    public var cachePolicy: URLRequest.CachePolicy
    /// 其它请求头。
    public var headers: [String: String]

    /// 创建。
    public init(
        method: HTTPMethod,
        path: String,
        query: APIQuery = APIQuery(),
        body: Data? = nil,
        contentType: String? = nil,
        idempotencyKey: String? = nil,
        timeout: TimeInterval = APIRequest.defaultTimeout,
        authentication: APIAuthentication = .session,
        cachePolicy: URLRequest.CachePolicy = .reloadIgnoringLocalCacheData,
        headers: [String: String] = [:]
    ) {
        self.method = method
        self.path = path
        self.query = query
        self.body = body
        self.contentType = contentType
        self.idempotencyKey = idempotencyKey
        self.timeout = timeout
        self.authentication = authentication
        self.cachePolicy = cachePolicy
        self.headers = headers
    }

    /// GET。
    public static func get(_ path: String, query: APIQuery = APIQuery()) -> APIRequest {
        APIRequest(method: .get, path: path, query: query)
    }

    /// 不带请求体的 POST。
    public static func post(_ path: String) -> APIRequest {
        APIRequest(method: .post, path: path)
    }

    /// 带 JSON 请求体的 POST。
    public static func post(_ path: String, json body: some Encodable) throws -> APIRequest {
        APIRequest(method: .post, path: path, body: try APIJSON.makeEncoder().encode(body))
    }

    /// 带 JSON 请求体的 PATCH。
    public static func patch(_ path: String, json body: some Encodable) throws -> APIRequest {
        APIRequest(method: .patch, path: path, body: try APIJSON.makeEncoder().encode(body))
    }

    /// DELETE。
    public static func delete(_ path: String) -> APIRequest {
        APIRequest(method: .delete, path: path)
    }

    /// 换成指定的凭据。
    public func authenticated(_ authentication: APIAuthentication) -> APIRequest {
        var copy = self
        copy.authentication = authentication
        return copy
    }

    /// 带上幂等键。
    public func idempotencyKey(_ key: String) -> APIRequest {
        var copy = self
        copy.idempotencyKey = key
        return copy
    }
}
