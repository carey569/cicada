import CicadaApplication
import Foundation
import os

/// Cicada 服务器的 HTTP 客户端（统一请求层）。
///
/// - 地址和令牌：每个请求从 ``CredentialProvider`` 读当前凭据，带 `Authorization: Bearer`；登录请求用
///   ``APIAuthentication/anonymous(server:)``。
/// - 请求头：非 GET 请求带 `X-Cicada-Csrf: 1`；有幂等键时带 `Idempotency-Key`。
/// - 响应：解开 `{code, message, data, requestId}`，`code != "OK"` 或 HTTP 出错时抛出 ``APIError``；
///   没连上时是 `NETWORK_ERROR` / `TIMEOUT`；任务被取消时抛出 `CancellationError`。
/// - 401（登录时的「密码不正确」除外）：先调用 `onUnauthorized`（App 据此回到登录页），再抛出错误。
///
/// 文件上传和下载走后台 `URLSession`，用 ``urlRequest(for:)`` 生成请求、``decode(_:data:response:sentWith:)``
/// 解析结果，401 的处理和这里一致。
public final class APIClient: Sendable {
    /// 令牌失效时的回调，参数是那个请求用的凭据。
    public typealias UnauthorizedHandler = @Sendable (Credential) -> Void

    /// 发请求用的会话。
    public let session: URLSession
    private let credentials: any CredentialProvider
    private let onUnauthorized: UnauthorizedHandler?
    private let logger = Logger(subsystem: "ai.cicada", category: "api")

    /// 创建。
    ///
    /// - Parameters:
    ///   - credentials: 当前凭据（App 里是 `CachedTokenStore`）。
    ///   - session: 发请求用的会话，默认 ``makeSession(wifiOnly:timeout:)``。
    ///   - onUnauthorized: 令牌失效时的回调。
    public init(
        credentials: any CredentialProvider,
        session: URLSession = APIClient.makeSession(),
        onUnauthorized: UnauthorizedHandler? = nil
    ) {
        self.credentials = credentials
        self.session = session
        self.onUnauthorized = onUnauthorized
    }

    /// 同样的凭据和 401 处理，换一个会话（如带磁盘缓存的图片会话）。
    public func using(session: URLSession) -> APIClient {
        APIClient(credentials: credentials, session: session, onUnauthorized: onUnauthorized)
    }

    /// 普通请求用的会话：不存 Cookie、不缓存。
    ///
    /// - Parameters:
    ///   - wifiOnly: 只走 Wi-Fi（不用蜂窝、个人热点和低数据模式），相册同步用。
    ///   - timeout: 超时（秒）；单个请求还可以用 ``APIRequest/timeout`` 改。
    public static func makeSession(wifiOnly: Bool = false, timeout: TimeInterval = APIRequest.defaultTimeout)
        -> URLSession
    {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = timeout
        configuration.httpShouldSetCookies = false
        configuration.httpCookieAcceptPolicy = .never
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        if wifiOnly {
            configuration.allowsCellularAccess = false
            configuration.allowsExpensiveNetworkAccess = false
            configuration.allowsConstrainedNetworkAccess = false
        }
        return URLSession(configuration: configuration)
    }

    // MARK: - 发请求

    /// 发请求，解开统一响应体，返回 `data`。
    public func send<Response: Decodable>(_ request: APIRequest, as type: Response.Type = Response.self)
        async throws -> Response
    {
        let (urlRequest, credential) = try await urlRequest(for: request)
        let (data, response) = try await perform(urlRequest)
        return try decode(type, data: data, response: response, sentWith: credential)
    }

    /// 发请求，不关心 `data`（删除等返回 `null` 的接口）。
    public func send(_ request: APIRequest) async throws {
        let (urlRequest, credential) = try await urlRequest(for: request)
        let (data, response) = try await perform(urlRequest)
        _ = try checkedHead(data: data, response: response, sentWith: credential)
    }

    /// 发请求，成功时直接返回响应体（原文件、缩略图等不套统一响应体的接口）；出错时按统一响应体抛出 ``APIError``。
    public func data(for request: APIRequest) async throws -> (Data, HTTPURLResponse) {
        let (urlRequest, credential) = try await urlRequest(for: request)
        let (data, response) = try await perform(urlRequest)
        guard (200..<300).contains(response.statusCode) else {
            throw failure(data: data, response: response, sentWith: credential)
        }
        return (data, response)
    }

    /// 从磁盘文件流式上传请求体并解开统一响应体，不把大文件读进内存（分享扩展等场景用）。
    public func upload<Response: Decodable>(
        _ request: APIRequest,
        fromFile fileURL: URL,
        as type: Response.Type = Response.self
    ) async throws -> Response {
        let (urlRequest, credential) = try await urlRequest(for: request)
        let (data, response) = try await performUpload(urlRequest, fromFile: fileURL)
        return try decode(type, data: data, response: response, sentWith: credential)
    }

    // MARK: - 给后台 URLSession 用

    /// 生成完整的 `URLRequest`（地址、令牌、CSRF、幂等键、超时、缓存策略），以及所用的凭据。
    ///
    /// - Throws: 需要登录但没登录时抛出 ``APIError/notSignedIn``。
    public func urlRequest(for request: APIRequest) async throws -> (URLRequest, Credential?) {
        let credential: Credential?
        let server: URL
        switch request.authentication {
        case .session:
            guard let current = try await credentials.load() else { throw APIError.notSignedIn }
            credential = current
            server = current.server
        case .credential(let explicit):
            credential = explicit
            server = explicit.server
        case .anonymous(let target):
            credential = nil
            server = target
        }
        guard var components = URLComponents(url: server, resolvingAgainstBaseURL: false) else {
            throw APIError(code: APIErrorCode.invalidArgument, message: "服务器地址不对", httpStatus: 0)
        }
        components.percentEncodedPath = Self.encodedPath(request.path)
        components.percentEncodedQuery = request.query.percentEncoded
        components.fragment = nil
        guard let url = components.url else {
            throw APIError(code: APIErrorCode.invalidArgument, message: "请求地址不对", httpStatus: 0)
        }
        var urlRequest = URLRequest(url: url, cachePolicy: request.cachePolicy, timeoutInterval: request.timeout)
        urlRequest.httpMethod = request.method.rawValue
        urlRequest.setValue("application/json", forHTTPHeaderField: "Accept")
        if let credential {
            urlRequest.setValue("Bearer \(credential.token)", forHTTPHeaderField: APIHeader.authorization)
        }
        if request.method != .get {
            urlRequest.setValue("1", forHTTPHeaderField: APIHeader.csrf)
        }
        if let body = request.body {
            urlRequest.httpBody = body
            urlRequest.setValue(request.contentType ?? "application/json", forHTTPHeaderField: "Content-Type")
        } else if let contentType = request.contentType {
            urlRequest.setValue(contentType, forHTTPHeaderField: "Content-Type")
        }
        if let key = request.idempotencyKey {
            urlRequest.setValue(key, forHTTPHeaderField: APIHeader.idempotencyKey)
        }
        for (name, value) in request.headers {
            urlRequest.setValue(value, forHTTPHeaderField: name)
        }
        return (urlRequest, credential)
    }

    /// 解析一个响应（后台 `URLSession` 交回的结果也用它）：成功返回 `data`，失败抛出 ``APIError``（401 时通知会话）。
    ///
    /// - Parameter credential: 发请求时用的凭据（``urlRequest(for:)`` 返回的），用来判断 401 是不是当前令牌的。
    public func decode<Response: Decodable>(
        _ type: Response.Type,
        data: Data,
        response: HTTPURLResponse,
        sentWith credential: Credential?
    ) throws -> Response {
        let head = try checkedHead(data: data, response: response, sentWith: credential)
        do {
            let envelope = try APIJSON.makeDecoder().decode(Envelope<Response>.self, from: data)
            guard let payload = envelope.data else {
                throw APIError.invalidResponse(status: response.statusCode, requestId: head.requestId)
            }
            return payload
        } catch let error as APIError {
            throw error
        } catch {
            logger.error(
                "解析 \(response.url?.path() ?? "", privacy: .public) 的响应失败：\(String(describing: error), privacy: .public)"
            )
            throw APIError.invalidResponse(status: response.statusCode, requestId: head.requestId)
        }
    }

    /// 把传输错误转成 ``APIError``：超时 → `TIMEOUT`，其它 → `NETWORK_ERROR`；被取消 → `CancellationError`。
    public static func transportError(_ error: any Error) -> any Error {
        if error is CancellationError || error is APIError { return error }
        guard let urlError = error as? URLError else {
            return APIError(code: APIErrorCode.networkError, message: "网络连接失败", httpStatus: 0)
        }
        switch urlError.code {
        case .cancelled:
            return CancellationError()
        case .timedOut:
            return APIError(code: APIErrorCode.timeout, message: "请求超时", httpStatus: 0)
        default:
            return APIError(
                code: APIErrorCode.networkError,
                message: "网络连接失败：\(urlError.localizedDescription)",
                httpStatus: 0
            )
        }
    }

    // MARK: - 内部

    /// 路径里允许出现的字符（已经编码好的路径只含这些）。
    private static let encodedPathCharacters = CharacterSet.urlPathAllowed.union(CharacterSet(charactersIn: "%"))

    /// 以 `/` 开头、编码好的路径；调用方没编码（含空格、中文等）时按路径规则编码，免得 `URLComponents` 出错。
    static func encodedPath(_ path: String) -> String {
        let absolute = path.hasPrefix("/") ? path : "/" + path
        let isEncoded =
            absolute.unicodeScalars.allSatisfy { encodedPathCharacters.contains($0) }
            && absolute.removingPercentEncoding != nil
        guard !isEncoded else { return absolute }
        return absolute.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? absolute
    }

    private func perform(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            let converted = Self.transportError(error)
            if !(converted is CancellationError) {
                logger.notice(
                    "\(request.httpMethod ?? "", privacy: .public) \(request.url?.path() ?? "", privacy: .public) 没连上：\(String(describing: error), privacy: .public)"
                )
            }
            throw converted
        }
        guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse(status: 0) }
        return (data, http)
    }

    private func performUpload(_ request: URLRequest, fromFile fileURL: URL) async throws -> (Data, HTTPURLResponse) {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.upload(for: request, fromFile: fileURL)
        } catch {
            let converted = Self.transportError(error)
            if !(converted is CancellationError) {
                logger.notice(
                    "\(request.httpMethod ?? "", privacy: .public) \(request.url?.path() ?? "", privacy: .public) 上传没连上：\(String(describing: error), privacy: .public)"
                )
            }
            throw converted
        }
        guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse(status: 0) }
        return (data, http)
    }

    /// 检查统一响应体的头：`code == "OK"` 且是 2xx 时返回，否则抛出 ``APIError``。
    private func checkedHead(data: Data, response: HTTPURLResponse, sentWith credential: Credential?) throws
        -> ErrorEnvelope
    {
        guard (200..<300).contains(response.statusCode),
            let head = try? APIJSON.makeDecoder().decode(ErrorEnvelope.self, from: data),
            head.code == APIErrorCode.ok
        else {
            throw failure(data: data, response: response, sentWith: credential)
        }
        return head
    }

    /// 出错的响应转成 ``APIError``；401 时通知会话。
    private func failure(data: Data, response: HTTPURLResponse, sentWith credential: Credential?) -> APIError {
        let status = response.statusCode
        let head = try? APIJSON.makeDecoder().decode(ErrorEnvelope.self, from: data)
        let retryAfter =
            response.value(forHTTPHeaderField: APIHeader.retryAfter).flatMap {
                Int($0.trimmingCharacters(in: .whitespaces))
            } ?? head?.details?.retryAfterSeconds
        let error: APIError
        if let head {
            error = APIError(
                code: head.code,
                message: head.message ?? head.code,
                httpStatus: status,
                requestId: head.requestId,
                retryAfter: retryAfter
            )
        } else if (200..<300).contains(status) {
            error = APIError.invalidResponse(status: status)
        } else {
            error = APIError(
                code: APIError.code(forStatus: status),
                message: HTTPURLResponse.localizedString(forStatusCode: status),
                httpStatus: status,
                retryAfter: retryAfter
            )
        }
        logger.notice(
            "\(response.url?.path() ?? "", privacy: .public) 返回 \(status)：\(error.code, privacy: .public)，请求编号 \(error.requestId ?? "-", privacy: .public)"
        )
        if error.isUnauthorized, let credential {
            onUnauthorized?(credential)
        }
        return error
    }
}

/// 没有凭据的提供者（只发不需要登录的请求，或请求里指定凭据时用）。
public struct NoCredentials: CredentialProvider {
    /// 创建。
    public init() {}

    public func load() async throws -> Credential? { nil }
}
