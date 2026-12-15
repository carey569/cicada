import CicadaApplication
import CicadaDomain
import Foundation
import Testing

@testable import CicadaAdapters

private struct Echo: Decodable, Equatable {
    let value: String
}

private struct Body: Encodable {
    let text: String
    let capturedAt: Date
}

@Suite("HTTP 客户端")
struct APIClientTests {
    @Test("GET：地址、令牌、不带 CSRF；查询参数重复的键、严格编码")
    func getRequest() async throws {
        let api = TestClient(replying: .ok(#"{"value": "好"}"#))
        var query = APIQuery()
        query.add("q", "C++ 跑步&x=1")
        query.add("kind", ["text", "audio"])
        query.add("empty", "")
        query.add("missing", nil as String?)
        query.add("page", 2)
        query.add("since", Date(timeIntervalSince1970: 1_797_235_509))
        let echo = try await api.client.send(.get("/api/v1/records", query: query), as: Echo.self)
        #expect(echo == Echo(value: "好"))

        let request = try #require(api.requests.first)
        let url = try #require(request.url)
        #expect(url.host() == api.server.host())
        #expect(url.path() == "/api/v1/records")
        #expect(
            url.query(percentEncoded: true)
                == "q=C%2B%2B%20%E8%B7%91%E6%AD%A5%26x%3D1&kind=text&kind=audio&page=2&since=2026-12-14T08%3A05%3A09Z")
        #expect(request.httpMethod == "GET")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer tok")
        #expect(request.value(forHTTPHeaderField: "X-Cicada-Csrf") == nil)
        #expect(request.value(forHTTPHeaderField: "Accept") == "application/json")
        #expect(request.timeoutInterval == 15)
    }

    @Test("写请求：CSRF、JSON 请求体、幂等键")
    func postRequest() async throws {
        let api = TestClient(replying: .ok(#"{"value": "ok"}"#, status: 201))
        let request = try APIRequest.post(
            "/api/v1/records", json: Body(text: "记一笔", capturedAt: Date(timeIntervalSince1970: 1_797_235_509))
        ).idempotencyKey("6F9619FF-8B86-D011-B42D-00C04FC964FF")
        _ = try await api.client.send(request, as: Echo.self)

        let sent = try #require(api.requests.first)
        #expect(sent.httpMethod == "POST")
        #expect(sent.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
        #expect(sent.value(forHTTPHeaderField: "Content-Type") == "application/json")
        #expect(sent.value(forHTTPHeaderField: "Idempotency-Key") == "6F9619FF-8B86-D011-B42D-00C04FC964FF")
        #expect(api.body()?["text"] as? String == "记一笔")
        let capturedAt = try #require(api.body()?["capturedAt"] as? String)
        #expect(RFC3339.date(from: capturedAt) == Date(timeIntervalSince1970: 1_797_235_509))
    }

    @Test("data 为 null 的接口；DELETE 也带 CSRF")
    func voidResponse() async throws {
        let api = TestClient(replying: .ok("null"))
        try await api.client.send(.delete("/api/v1/devices/3"))
        #expect(api.requests.first?.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
        await #expect(throws: APIError.self) {
            _ = try await api.client.send(.get("/api/v1/x"), as: Echo.self)
        }
    }

    @Test("错误响应：错误码、说明、状态、请求编号")
    func errorEnvelope() async throws {
        let api = TestClient(replying: .error(404, "RECORD_NOT_FOUND"))
        do {
            _ = try await api.client.send(.get("/api/v1/records/9"), as: Echo.self)
            Issue.record("应该抛错")
        } catch let error as APIError {
            #expect(error.code == "RECORD_NOT_FOUND")
            #expect(error.message == "服务器说明")
            #expect(error.httpStatus == 404)
            #expect(error.requestId == "req-9")
            #expect(error.isClientError)
            #expect(!error.isTransient)
            #expect(!error.isUnauthorized)
        }
        #expect(api.unauthorized.values.isEmpty)
    }

    @Test("限流：Retry-After 头，或错误详情里的 retryAfterSeconds")
    func retryAfter() async throws {
        let header = TestClient(replying: .error(429, "LOGIN_THROTTLED", headers: ["Retry-After": "120"]))
        let fromHeader = await #expect(throws: APIError.self) {
            _ = try await header.client.send(.get("/api/v1/x"), as: Echo.self)
        }
        #expect(fromHeader?.retryAfter == 120)

        let details = TestClient(replying: .error(429, "LOGIN_THROTTLED", data: #"{"retryAfterSeconds": 30}"#))
        let fromData = await #expect(throws: APIError.self) {
            _ = try await details.client.send(.get("/api/v1/x"), as: Echo.self)
        }
        #expect(fromData?.retryAfter == 30)
    }

    @Test("不是统一响应体：按 HTTP 状态给错误码")
    func nonEnvelope() async throws {
        let cases: [(Int, String, String)] = [
            (502, "<html>Bad Gateway</html>", "UNAVAILABLE"),
            (500, "oops", "INTERNAL"),
            (413, "", "PAYLOAD_TOO_LARGE"),
            (200, "not json", "INTERNAL"),
            (200, #"{"code":"OK","message":"成功","data":{"other":1},"requestId":"r"}"#, "INTERNAL"),
        ]
        for (status, body, code) in cases {
            let api = TestClient(replying: .response(status: status, body: body, headers: [:]))
            let error = await #expect(throws: APIError.self) {
                _ = try await api.client.send(.get("/api/v1/x"), as: Echo.self)
            }
            #expect(error?.code == code, "HTTP \(status)")
            #expect(error?.httpStatus == status)
        }
    }

    @Test("401：通知会话（登录时的密码错误、匿名请求除外）")
    func unauthorized() async throws {
        let expired = TestClient(replying: .error(401, "UNAUTHENTICATED"))
        let error = await #expect(throws: APIError.self) {
            _ = try await expired.client.send(.get("/api/v1/auth/me"), as: Echo.self)
        }
        #expect(error?.isUnauthorized == true)
        #expect(expired.unauthorized.values == ["tok"])

        let wrongPassword = TestClient(replying: .error(401, "LOGIN_FAILED"))
        let login = APIRequest.post("/api/v1/devices").authenticated(.anonymous(server: wrongPassword.server))
        let loginError = await #expect(throws: APIError.self) { try await wrongPassword.client.send(login) }
        #expect(loginError?.isUnauthorized == false)
        #expect(loginError?.code == "LOGIN_FAILED")
        #expect(wrongPassword.unauthorized.values.isEmpty)
        #expect(wrongPassword.requests.first?.value(forHTTPHeaderField: "Authorization") == nil)

        let explicit = TestClient(replying: .error(401, "UNAUTHENTICATED"))
        let other = Credential(server: explicit.server, token: "other", deviceId: "1", deviceName: "x")
        await #expect(throws: APIError.self) {
            try await explicit.client.send(APIRequest.get("/api/v1/x").authenticated(.credential(other)))
        }
        #expect(explicit.unauthorized.values == ["other"])
        #expect(explicit.requests.first?.value(forHTTPHeaderField: "Authorization") == "Bearer other")
    }

    @Test("没登录时不发请求")
    func notSignedIn() async throws {
        let api = TestClient(replying: .ok("null"), signedIn: false)
        await #expect(throws: APIError.notSignedIn) { try await api.client.send(.get("/api/v1/x")) }
        #expect(api.requests.isEmpty)
    }

    @Test("没连上：网络错误、超时")
    func transport() async throws {
        let offline = TestClient(replying: .failure(.notConnectedToInternet))
        let networkError = await #expect(throws: APIError.self) { try await offline.client.send(.get("/api/v1/x")) }
        #expect(networkError?.code == "NETWORK_ERROR")
        #expect(networkError?.httpStatus == 0)
        #expect(networkError?.isTransient == true)

        let slow = TestClient(replying: .failure(.timedOut))
        let timeout = await #expect(throws: APIError.self) { try await slow.client.send(.get("/api/v1/x")) }
        #expect(timeout?.code == "TIMEOUT")
        #expect(APIClient.transportError(URLError(.cancelled)) is CancellationError)
    }

    @Test("文件下载：成功时原样返回，出错时按统一响应体")
    func rawData() async throws {
        let api = TestClient { request in
            request.url?.path().hasSuffix("/thumbnail") == true
                ? .response(status: 200, body: "JPEGDATA", headers: ["Content-Type": "image/jpeg"])
                : .error(404, "THUMBNAIL_UNAVAILABLE")
        }
        let (data, response) = try await api.client.data(for: .get("/api/v1/records/1/thumbnail"))
        #expect(String(decoding: data, as: UTF8.self) == "JPEGDATA")
        #expect(response.value(forHTTPHeaderField: "Content-Type") == "image/jpeg")
        let error = await #expect(throws: APIError.self) {
            _ = try await api.client.data(for: .get("/api/v1/records/2/preview"))
        }
        #expect(error?.code == "THUMBNAIL_UNAVAILABLE")
    }

    @Test("路径：已编码的原样用，没编码的补上编码")
    func paths() {
        #expect(APIClient.encodedPath("/api/v1/records/12") == "/api/v1/records/12")
        #expect(APIClient.encodedPath("api/v1/x%20y") == "/api/v1/x%20y")
        #expect(APIClient.encodedPath("/api/v1/标签 a") == "/api/v1/%E6%A0%87%E7%AD%BE%20a")
        #expect(APIPath.segment("a/b c") == "a%2Fb%20c")
        #expect(APIPath.normalize("https://x.com/api/v1/records/1/file") == "/api/v1/records/1/file")
    }
}

@Suite("错误提示")
struct ErrorMessagesTests {
    @Test("登记过的错误码用中文提示；没登记的带请求编号")
    func messages() {
        func error(_ code: String, requestId: String? = nil, retryAfter: Int? = nil) -> APIError {
            APIError(code: code, message: "服务器说明", httpStatus: 400, requestId: requestId, retryAfter: retryAfter)
        }
        #expect(error("LOGIN_FAILED").userMessage == "密码不正确")
        #expect(error("PASSWORD_NOT_SET").userMessage == "还没有设置密码，请在服务器上运行 cicada set-password")
        #expect(error("LOGIN_THROTTLED").userMessage == "尝试次数太多，请稍后再试")
        #expect(error("LOGIN_THROTTLED", retryAfter: 45).userMessage == "尝试次数太多，请 45 秒后再试")
        #expect(error("LOGIN_THROTTLED", retryAfter: 61).userMessage == "尝试次数太多，请 2 分钟后再试")
        #expect(error("NETWORK_ERROR").userMessage == "网络连接失败")
        #expect(error("TIMEOUT").userMessage == "请求超时，请重试")
        #expect(error("SOMETHING_NEW", requestId: "abc").userMessage == "系统繁忙，请稍后重试（请求编号：abc）")
        #expect(error("SOMETHING_NEW").userMessage == "系统繁忙，请稍后重试")
        #expect(ErrorMessages.message(for: CancellationError()) == "已取消")
        #expect(ErrorMessages.message(for: SessionError.invalidServer) == "服务器地址不对，要以 https:// 开头")
        #expect(ErrorMessages.message(for: CocoaError(.fileNoSuchFile)) == "系统繁忙，请稍后重试")
        #expect(ErrorMessages.table.count == 42)
        #expect(!ErrorMessages.shouldPresent(CancellationError()))
        #expect(!ErrorMessages.shouldPresent(APIError(code: "UNAUTHENTICATED", message: "", httpStatus: 401)))
        #expect(ErrorMessages.shouldPresent(APIError(code: "LOGIN_FAILED", message: "", httpStatus: 401)))
        #expect(ErrorMessages.shouldPresent(error("NETWORK_ERROR")))
    }
}
