import CicadaAdapters
import CicadaApplication
import Foundation
import Synchronization

/// 拦截请求的假服务器。每个测试用 ``start(_:)`` 拿一个自己的主机名，测试之间可以并行。
final class MockServer: URLProtocol, @unchecked Sendable {
    /// 一次回复。
    enum Reply: Sendable {
        /// HTTP 响应。
        case response(status: Int, body: String, headers: [String: String])
        /// 没连上（网络错误、超时）。
        case failure(URLError.Code)

        /// 成功的统一响应体。
        static func ok(_ data: String, status: Int = 200) -> Reply {
            .response(
                status: status, body: #"{"code":"OK","message":"成功","data":\#(data),"requestId":"req-1"}"#,
                headers: ["Content-Type": "application/json"])
        }

        /// 失败的统一响应体。
        static func error(
            _ status: Int, _ code: String, data: String = "null", headers: [String: String] = [:]
        ) -> Reply {
            .response(
                status: status,
                body: #"{"code":"\#(code)","message":"服务器说明","data":\#(data),"requestId":"req-9"}"#,
                headers: headers)
        }
    }

    typealias Handler = @Sendable (URLRequest) -> Reply

    private static let handlers = Mutex<[String: Handler]>([:])
    private static let recorded = Mutex<[String: [URLRequest]]>([:])

    /// 开一个假服务器，返回它的地址。
    static func start(_ handler: @escaping Handler) -> URL {
        let host = "t\(UUID().uuidString.prefix(8).lowercased()).example.com"
        handlers.withLock { $0[host] = handler }
        return URL(string: "https://\(host)") ?? URL(filePath: "/")
    }

    /// 只回同一个响应的假服务器。
    static func start(replying reply: Reply) -> URL {
        start { _ in reply }
    }

    /// 发到某个服务器的全部请求（请求体已读出放进 `httpBody`）。
    static func requests(to server: URL) -> [URLRequest] {
        recorded.withLock { $0[server.host() ?? ""] ?? [] }
    }

    /// 用这个假服务器的会话。
    static func session() -> URLSession {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [MockServer.self]
        return URLSession(configuration: configuration)
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var copy = request
        if copy.httpBody == nil, let stream = request.httpBodyStream {
            copy.httpBody = Self.read(stream)
        }
        let host = request.url?.host() ?? ""
        Self.recorded.withLock { $0[host, default: []].append(copy) }
        guard let handler = Self.handlers.withLock({ $0[host] }), let url = request.url else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotFindHost))
            return
        }
        switch handler(copy) {
        case .failure(let code):
            client?.urlProtocol(self, didFailWithError: URLError(code))
        case .response(let status, let body, let headers):
            guard
                let response = HTTPURLResponse(
                    url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)
            else {
                client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
                return
            }
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    override func stopLoading() {}

    private static func read(_ stream: InputStream) -> Data {
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let count = stream.read(&buffer, maxLength: buffer.count)
            if count <= 0 { break }
            data.append(buffer, count: count)
        }
        return data
    }
}

/// 固定凭据。
struct StaticCredentials: CredentialProvider {
    let credential: Credential?

    func load() async throws -> Credential? { credential }
}

/// 记下 401 回调收到的令牌。
final class UnauthorizedLog: Sendable {
    private let tokens = Mutex<[String]>([])

    var values: [String] { tokens.withLock { $0 } }

    func record(_ credential: Credential) {
        tokens.withLock { $0.append(credential.token) }
    }
}

/// 连着假服务器的客户端。
struct TestClient {
    let server: URL
    let credential: Credential
    let unauthorized = UnauthorizedLog()
    let client: APIClient

    init(signedIn: Bool = true, _ handler: @escaping MockServer.Handler) {
        server = MockServer.start(handler)
        credential = Credential(server: server, token: "tok", deviceId: "7", deviceName: "iPhone")
        let log = unauthorized
        client = APIClient(
            credentials: StaticCredentials(credential: signedIn ? credential : nil),
            session: MockServer.session(),
            onUnauthorized: { log.record($0) }
        )
    }

    init(replying reply: MockServer.Reply, signedIn: Bool = true) {
        self.init(signedIn: signedIn) { _ in reply }
    }

    var requests: [URLRequest] { MockServer.requests(to: server) }

    /// 请求体解析成 JSON 对象。
    func body(_ index: Int = 0) -> [String: Any]? {
        guard requests.indices.contains(index), let data = requests[index].httpBody else { return nil }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    }
}
