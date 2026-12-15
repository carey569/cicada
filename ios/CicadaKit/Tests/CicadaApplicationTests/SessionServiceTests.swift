import CicadaApplication
import CicadaDomain
import Foundation
import Synchronization
import Testing

/// 假的登录接口：密码是 secret 时签发令牌。
actor FakeSessionGateway: SessionGateway {
    var registered: [(server: URL, name: String)] = []
    var logoutCount = 0
    var logoutError: (any Error)?
    var meError: (any Error)?

    func setLogoutError(_ error: (any Error)?) { logoutError = error }
    func setMeError(_ error: (any Error)?) { meError = error }

    func registerDevice(server: URL, password: String, name: String) throws -> Credential {
        guard password == "secret" else {
            throw APIError(code: APIErrorCode.loginFailed, message: "密码不对", httpStatus: 401)
        }
        registered.append((server, name))
        return Credential(
            server: server, token: "tok-\(registered.count)", deviceId: "\(registered.count)", deviceName: name)
    }

    func currentSession() throws -> SessionInfo {
        if let meError { throw meError }
        return SessionInfo(timeZoneIdentifier: "Asia/Shanghai", expiresAt: nil)
    }

    func logout() throws {
        logoutCount += 1
        if let logoutError { throw logoutError }
    }
}

/// 记下收到的登录状态变化。
actor RecordingListener: SessionListener {
    var events: [String] = []

    func sessionIsActive(_ credential: Credential) { events.append("active:\(credential.token)") }
    func sessionDidEnd(_ credential: Credential) { events.append("end:\(credential.token)") }
}

/// 数读了几次的存储。
actor CountingTokens: TokenStore {
    var credential: Credential?
    var loads = 0

    init(_ credential: Credential? = nil) { self.credential = credential }

    func load() -> Credential? {
        loads += 1
        return credential
    }

    func save(_ credential: Credential) { self.credential = credential }
    func clear() { credential = nil }
}

/// 钥匙串暂时读不出来（开机后还没解锁）。
actor LockedTokens: TokenStore {
    struct Locked: Error {}

    var locked = true
    let credential: Credential

    init(_ credential: Credential) { self.credential = credential }

    func unlock() { locked = false }

    func load() throws -> Credential? {
        if locked { throw Locked() }
        return credential
    }

    func save(_ credential: Credential) {}
    func clear() {}
}

@Suite("会话用例")
struct SessionServiceTests {
    private let gateway = FakeSessionGateway()
    private let tokens = FakeTokens()
    private let listener = RecordingListener()

    private func makeService() -> SessionService {
        SessionService(gateway: gateway, tokens: tokens, listeners: [listener])
    }

    @Test("服务器地址：去掉路径、转小写；没写 scheme 按 https；http 只允许本机")
    func normalizeServer() throws {
        #expect(
            try SessionService.normalizedServer(" https://Cicada.Example.com/some/path?q=1 ").absoluteString
                == "https://cicada.example.com")
        #expect(
            try SessionService.normalizedServer("cicada.example.com").absoluteString == "https://cicada.example.com")
        #expect(
            try SessionService.normalizedServer("https://cicada.example.com:8443/").absoluteString
                == "https://cicada.example.com:8443")
        #expect(try SessionService.normalizedServer("http://localhost:8000").absoluteString == "http://localhost:8000")
        #expect(throws: SessionError.invalidServer) { try SessionService.normalizedServer("http://cicada.example.com") }
        #expect(throws: SessionError.invalidServer) { try SessionService.normalizedServer("") }
        #expect(throws: SessionError.invalidServer) { try SessionService.normalizedServer("ftp://x.com") }
    }

    @Test("登录：换 app 令牌，存进钥匙串，通知同步引擎")
    func signIn() async throws {
        let service = makeService()
        let credential = try await service.signIn(
            server: "https://cicada.example.com/", password: "secret", deviceName: "  Carey 的 iPhone ")
        #expect(credential.server.absoluteString == "https://cicada.example.com")
        #expect(credential.deviceName == "Carey 的 iPhone")
        #expect(await tokens.load() == credential)
        #expect(await listener.events == ["active:tok-1"])
        #expect(try await service.restore() == credential)
    }

    @Test("登录失败不保存；设备名超长截断、空的用 iPhone")
    func signInFailures() async throws {
        let service = makeService()
        await #expect(throws: APIError.self) {
            try await service.signIn(server: "https://cicada.example.com", password: "wrong", deviceName: "x")
        }
        await #expect(throws: SessionError.invalidServer) {
            try await service.signIn(server: "http://cicada.example.com", password: "secret", deviceName: "x")
        }
        #expect(await tokens.load() == nil)
        #expect(await listener.events.isEmpty)

        _ = try await service.signIn(server: "cicada.example.com", password: "secret", deviceName: "")
        _ = try await service.signIn(
            server: "cicada.example.com", password: "secret", deviceName: String(repeating: "长", count: 100))
        let names = await gateway.registered.map(\.name)
        #expect(names == ["iPhone", String(repeating: "长", count: 64)])
    }

    @Test("退出登录：通知服务器，删凭据，通知引擎；没网也照样退出")
    func signOut() async throws {
        let service = makeService()
        try await service.signIn(server: "cicada.example.com", password: "secret", deviceName: "x")
        await gateway.setLogoutError(APIError(code: APIErrorCode.networkError, message: "没网", httpStatus: 0))
        await service.signOut()
        #expect(await gateway.logoutCount == 1)
        #expect(await tokens.load() == nil)
        #expect(await listener.events == ["active:tok-1", "end:tok-1"])

        await service.signOut()
        #expect(await gateway.logoutCount == 1, "没登录时不调用接口")
    }

    @Test("令牌失效：只有失效的是当前令牌才退出")
    func expire() async throws {
        let service = makeService()
        try await service.signIn(server: "cicada.example.com", password: "secret", deviceName: "x")
        #expect(await service.expire(token: "old") == false)
        #expect(await tokens.load() != nil)
        #expect(await service.expire(token: "tok-1"))
        #expect(await tokens.load() == nil)
        #expect(await listener.events == ["active:tok-1", "end:tok-1"])
        #expect(await gateway.logoutCount == 0)
    }

    @Test("确认登录状态：返回时区，令牌有效时通知引擎")
    func refresh() async throws {
        let service = makeService()
        try await service.signIn(server: "cicada.example.com", password: "secret", deviceName: "x")
        let info = try await service.refresh()
        #expect(info.timeZone == TimeZone(identifier: "Asia/Shanghai"))
        #expect(await listener.events == ["active:tok-1", "active:tok-1"])

        await gateway.setMeError(APIError(code: APIErrorCode.unauthenticated, message: "", httpStatus: 401))
        await #expect(throws: APIError.self) { try await service.refresh() }
        #expect(await listener.events.count == 2)
    }
}

@Suite("凭据缓存")
struct CachedTokenStoreTests {
    @Test("钥匙串读不出来时抛错、不缓存，解锁后能读到")
    func lockedKeychain() async throws {
        let backing = LockedTokens(testCredential)
        let cache = CachedTokenStore(backing: backing)
        let service = SessionService(gateway: FakeSessionGateway(), tokens: cache)
        await #expect(throws: LockedTokens.Locked.self) { try await service.restore() }
        await backing.unlock()
        #expect(try await service.restore() == testCredential)
    }

    @Test("只读一次钥匙串；保存和删除同时更新缓存")
    func caches() async throws {
        let backing = CountingTokens(testCredential)
        let cache = CachedTokenStore(backing: backing)
        #expect(try await cache.load() == testCredential)
        #expect(try await cache.load() == testCredential)
        #expect(await backing.loads == 1)

        let other = Credential(server: testServer, token: "new", deviceId: "2", deviceName: "x")
        try await cache.save(other)
        #expect(try await cache.load() == other)
        #expect(await backing.credential == other)

        try await cache.clear()
        #expect(try await cache.load() == nil)
        #expect(await backing.credential == nil)
        #expect(await backing.loads == 1)
    }
}
