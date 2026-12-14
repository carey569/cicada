import CicadaSyncApplication
import CicadaSyncDomain
import Foundation
import Synchronization
import Testing

@testable import CicadaSyncAdapters

private let now = Date(timeIntervalSince1970: 1_800_000_000)
private let server = URL(string: "https://cicada.example.com")!
private let credential = Credential(server: server, token: "tok", deviceId: "1", deviceName: "iPhone")

private func item(_ id: String, offset: TimeInterval, status: SyncStatus = .pending) throws -> SyncItem {
    var item = SyncItem.discovered(
        key: "k-\(id)",
        localIdentifier: id,
        createdAt: now.addingTimeInterval(offset),
        syncStartedAt: now,
        now: now
    )
    if status != .pending {
        try item.markLookedUp(known: false, now: now)
        try item.markExported(
            ExportedOriginal(
                cacheFileName: "k-\(id).heic", fileName: "\(id).HEIC", mimeType: "image/heic", byteCount: 100),
            now: now
        )
        if status == .uploading { try item.markUploading(now: now) }
    }
    return item
}

@Suite("SQLite 同步队列")
struct SQLiteSyncStoreTests {
    @Test("插入不覆盖已有的，保存只更新已有的")
    func insertAndSave() async throws {
        let store = try SQLiteSyncStore(url: nil)
        let first = try item("a", offset: 1)
        #expect(try await store.insert([first, try item("b", offset: 2)]) == 2)
        #expect(try await store.insert([first]) == 0)

        var changed = first
        try changed.markLookedUp(known: true, now: now)
        try await store.save(changed)
        #expect(try await store.item(forKey: "k-a") == changed)

        try await store.delete(keys: ["k-b"])
        try await store.save(try item("b", offset: 2))
        #expect(try await store.item(forKey: "k-b") == nil, "save 不会把删掉的项写回来")
    }

    @Test("所有字段都能原样读回")
    func roundTrip() async throws {
        let store = try SQLiteSyncStore(url: nil)
        var value = try item("a", offset: -5, status: .uploading)
        _ = try await store.insert([try item("a", offset: -5)])
        try value.recordFailure(reason: "502", now: now, policy: .standard)
        try value.markUploading(now: now)
        try value.markDone(serverStatus: .created, recordId: "9", now: now)
        try await store.save(value)
        #expect(try await store.item(forKey: "k-a") == value)
    }

    @Test("挑选候选：查询过、不在退避期、从新到旧；调试开关只看最新几张")
    func candidates() async throws {
        let store = try SQLiteSyncStore(url: nil)
        var looked: [SyncItem] = []
        for (id, offset) in [("a", 1.0), ("b", 2.0), ("c", 3.0), ("d", 4.0)] {
            var value = try item(id, offset: offset)
            if id != "d" { try value.markLookedUp(known: false, now: now) }
            looked.append(value)
        }
        _ = try await store.insert(looked)
        #expect(try await store.itemsNeedingLookup(limit: 10).map(\.key) == ["k-d"])
        #expect(
            try await store.exportCandidates(now: now, limit: 10, recentOnly: nil).map(\.key) == ["k-c", "k-b", "k-a"])
        #expect(try await store.exportCandidates(now: now, limit: 10, recentOnly: 2).map(\.key) == ["k-c"])

        var backoff = looked[2]
        try backoff.recordFailure(reason: "x", now: now, policy: .standard)
        try await store.save(backoff)
        #expect(try await store.exportCandidates(now: now, limit: 10, recentOnly: nil).map(\.key) == ["k-b", "k-a"])
        #expect(
            try await store.exportCandidates(now: now.addingTimeInterval(30), limit: 10, recentOnly: nil).map(\.key)
                == ["k-c", "k-b", "k-a"]
        )
    }

    @Test("缓存占用、各状态数量、问题列表")
    func aggregates() async throws {
        let store = try SQLiteSyncStore(url: nil)
        _ = try await store.insert([
            try item("a", offset: 1, status: .exported),
            try item("b", offset: 2, status: .uploading),
            try item("c", offset: 3),
        ])
        #expect(try await store.cacheUsage() == CacheUsage(files: 2, bytes: 200))
        #expect(try await store.counts() == [.exported: 1, .uploading: 1, .pending: 1])
        #expect(try await store.uploadCandidates(now: now, limit: 10).map(\.key) == ["k-a"])
        #expect(Set(try await store.items(withStatuses: [.exported, .uploading]).map(\.key)) == ["k-a", "k-b"])

        var skipped = try #require(try await store.item(forKey: "k-c"))
        try skipped.markSkipped(reason: "不支持的格式", now: now)
        try await store.save(skipped)
        #expect(try await store.problems(limit: 10).map(\.lastError) == ["不支持的格式"])

        try await store.deleteAll()
        #expect(try await store.counts().isEmpty)
    }

    @Test("设置项读写和删除；数据库文件重新打开后还在")
    func metaPersists() async throws {
        let url = FileManager.default.temporaryDirectory.appending(path: "cicada-\(UUID().uuidString).sqlite")
        defer { try? FileManager.default.removeItem(at: url) }
        do {
            let store = try SQLiteSyncStore(url: url)
            try await store.setMeta(.enabled, "1")
            try await store.setMeta(.enabled, "0")
            try await store.setMeta(.changeToken, "abc")
            try await store.setMeta(.changeToken, nil)
            _ = try await store.insert([try item("a", offset: 1)])
        }
        let reopened = try SQLiteSyncStore(url: url)
        #expect(try await reopened.meta(.enabled) == "0")
        #expect(try await reopened.meta(.changeToken) == nil)
        #expect(try await reopened.item(forKey: "k-a") != nil)
    }
}

@Suite("key、上传请求和响应归类")
struct UploadTests {
    @Test("key 是 sha256 的前 32 个十六进制字符")
    func assetKey() {
        let key = SHA256AssetKeying().key(for: "abc")
        #expect(key == "ba7816bf8f01cfea414140de5dae2223")
        #expect(SHA256AssetKeying().key(for: "1F2C/L0/001").count == 32)
    }

    @Test("上传请求带齐约定的请求头")
    func uploadRequest() throws {
        let job = UploadJob(
            key: "0123456789abcdef0123456789abcdef",
            fileURL: URL(fileURLWithPath: "/tmp/x.heic"),
            mimeType: "image/heic",
            fileName: "照片 1.HEIC",
            takenAt: now,
            isBackfill: true
        )
        let shanghai = try #require(TimeZone(identifier: "Asia/Shanghai"))
        let request = UploadRequestBuilder.request(for: job, credential: credential, timeZone: shanghai)
        #expect(request.httpMethod == "PUT")
        #expect(
            request.url?.absoluteString
                == "https://cicada.example.com/api/v1/photo-sync/assets/0123456789abcdef0123456789abcdef"
        )
        #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer tok")
        #expect(request.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
        #expect(request.value(forHTTPHeaderField: "Content-Type") == "image/heic")
        #expect(request.value(forHTTPHeaderField: "X-Cicada-Taken-At") == "2027-01-15T16:00:00+08:00")
        #expect(request.value(forHTTPHeaderField: "X-Cicada-File-Name") == "%E7%85%A7%E7%89%87%201.HEIC")
        #expect(request.value(forHTTPHeaderField: "X-Cicada-Backfill") == "1")

        let fresh = UploadJob(
            key: job.key,
            fileURL: job.fileURL,
            mimeType: "image/jpeg",
            fileName: "a.jpg",
            takenAt: nil,
            isBackfill: false
        )
        let plain = UploadRequestBuilder.request(for: fresh, credential: credential)
        #expect(plain.value(forHTTPHeaderField: "X-Cicada-Taken-At") == nil)
        #expect(plain.value(forHTTPHeaderField: "X-Cicada-Backfill") == nil)
    }

    @Test("按状态码和响应体归类上传结果")
    func classify() {
        func body(_ json: String) -> Data { Data(json.utf8) }
        let created = body(#"{"code":"OK","message":"成功","data":{"status":"created","recordId":"12"},"requestId":"r"}"#)
        let skipped = body(#"{"code":"OK","message":"成功","data":{"status":"skipped","recordId":null},"requestId":"r"}"#)
        let tooLarge = body(#"{"code":"FILE_TOO_LARGE","message":"文件太大","data":null,"requestId":"r"}"#)

        #expect(
            UploadResponseClassifier.classify(statusCode: 201, body: created, error: nil)
                == .uploaded(.created, recordId: "12"))
        #expect(
            UploadResponseClassifier.classify(statusCode: 200, body: skipped, error: nil)
                == .uploaded(.skipped, recordId: nil))
        #expect(
            UploadResponseClassifier.classify(statusCode: 413, body: tooLarge, error: nil)
                == .rejected(code: "FILE_TOO_LARGE", message: "文件太大")
        )
        #expect(UploadResponseClassifier.classify(statusCode: 401, body: Data(), error: nil) == .unauthorized)
        #expect(
            UploadResponseClassifier.classify(statusCode: nil, body: Data(), error: URLError(.cancelled)) == .cancelled)
        for status in [409, 429, 500, 502] {
            guard case .retryable = UploadResponseClassifier.classify(statusCode: status, body: Data(), error: nil)
            else {
                Issue.record("\(status) 应该可以重试")
                continue
            }
        }
        guard
            case .retryable = UploadResponseClassifier.classify(
                statusCode: nil, body: Data(), error: URLError(.timedOut))
        else {
            Issue.record("网络错误应该可以重试")
            return
        }
        guard case .retryable = UploadResponseClassifier.classify(statusCode: 200, body: body("{}"), error: nil) else {
            Issue.record("格式不对应该可以重试")
            return
        }
    }
}

/// 拦截请求、返回预设响应的 URLProtocol。
final class StubProtocol: URLProtocol, @unchecked Sendable {
    struct Stub: Sendable {
        let status: Int
        let body: String
        let headers: [String: String]
    }

    private static let state = Mutex<(stub: Stub?, requests: [URLRequest])>((nil, []))

    static func set(_ stub: Stub) { state.withLock { $0 = (stub, []) } }
    static var requests: [URLRequest] { state.withLock { $0.requests } }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var recorded = request
        if recorded.httpBody == nil, let stream = request.httpBodyStream {
            recorded.httpBody = Self.read(stream)
        }
        let stub = Self.state.withLock {
            $0.requests.append(recorded)
            return $0.stub
        }
        guard let stub, let url = request.url,
            let response = HTTPURLResponse(
                url: url, statusCode: stub.status, httpVersion: "HTTP/1.1", headerFields: stub.headers)
        else {
            client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
            return
        }
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(stub.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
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

@Suite("服务器接口客户端", .serialized)
struct HTTPCicadaAPITests {
    private func makeAPI() -> HTTPCicadaAPI {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubProtocol.self]
        let session = URLSession(configuration: config)
        return HTTPCicadaAPI(session: session, meteredSafeSession: session)
    }

    @Test("登录设备：成功返回令牌，请求带 CSRF 头")
    func registerDevice() async throws {
        StubProtocol.set(
            .init(
                status: 201,
                body: #"{"code":"OK","message":"成功","data":{"id":"3","name":"iPhone","token":"abc"},"requestId":"r"}"#,
                headers: [:]
            )
        )
        let result = try await makeAPI().registerDevice(server: server, password: "pw", name: "iPhone")
        #expect(result == Credential(server: server, token: "abc", deviceId: "3", deviceName: "iPhone"))
        let request = try #require(StubProtocol.requests.first)
        #expect(request.url?.absoluteString == "https://cicada.example.com/api/v1/devices")
        #expect(request.httpMethod == "POST")
        #expect(request.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
        let sent = try JSONSerialization.jsonObject(with: request.httpBody ?? Data()) as? [String: String]
        #expect(sent == ["password": "pw", "name": "iPhone"])
    }

    @Test("登录设备的错误码")
    func registerErrors() async throws {
        StubProtocol.set(.init(status: 401, body: #"{"code":"LOGIN_FAILED","message":"密码不对"}"#, headers: [:]))
        await #expect(throws: CicadaAPIError.loginFailed) {
            try await makeAPI().registerDevice(server: server, password: "x", name: "y")
        }
        StubProtocol.set(
            .init(status: 429, body: #"{"code":"LOGIN_THROTTLED","message":"稍后"}"#, headers: ["Retry-After": "60"]))
        await #expect(throws: CicadaAPIError.throttled(retryAfter: 60)) {
            try await makeAPI().registerDevice(server: server, password: "x", name: "y")
        }
        StubProtocol.set(.init(status: 409, body: #"{"code":"PASSWORD_NOT_SET","message":"未设置"}"#, headers: [:]))
        await #expect(throws: CicadaAPIError.passwordNotSet) {
            try await makeAPI().registerDevice(server: server, password: "x", name: "y")
        }
    }

    @Test("查询已有照片：带令牌；401 转成 unauthorized")
    func lookup() async throws {
        StubProtocol.set(
            .init(
                status: 200, body: #"{"code":"OK","message":"成功","data":{"known":["a"]},"requestId":"r"}"#, headers: [:]
            )
        )
        #expect(try await makeAPI().lookup(keys: ["a", "b"], credential: credential) == ["a"])
        let request = try #require(StubProtocol.requests.first)
        #expect(request.url?.absoluteString == "https://cicada.example.com/api/v1/photo-sync/lookup")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer tok")
        #expect(request.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")

        StubProtocol.set(.init(status: 401, body: #"{"code":"UNAUTHENTICATED","message":"请先登录"}"#, headers: [:]))
        await #expect(throws: CicadaAPIError.unauthorized) {
            try await makeAPI().lookup(keys: [], credential: credential)
        }
        StubProtocol.set(.init(status: 500, body: "oops", headers: [:]))
        do {
            _ = try await makeAPI().lookup(keys: [], credential: credential)
            Issue.record("500 应该抛错")
        } catch CicadaAPIError.server(let status, let code, _) {
            #expect(status == 500)
            #expect(code == "HTTP_500")
        }
    }
}

@Suite("缓存目录")
struct CacheDirectoryTests {
    @Test("写入、列出、删除")
    func files() throws {
        let url = FileManager.default.temporaryDirectory.appending(path: "cicada-cache-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: url) }
        let cache = try FileCacheDirectory(url: url)
        try Data("x".utf8).write(to: cache.fileURL(named: "a.heic"))
        #expect(cache.exists(named: "a.heic"))
        #expect(cache.fileNames() == ["a.heic"])
        cache.remove(named: "a.heic")
        cache.remove(named: "missing")
        #expect(!cache.exists(named: "a.heic"))
    }
}
