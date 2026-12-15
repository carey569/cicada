import Foundation
import Synchronization

/// 在内存里缓存登录凭据的 ``TokenStore``：HTTP 客户端每个请求都要读凭据，不必每次都读钥匙串。
///
/// 整个进程只用这一个实例（App、相册同步、HTTP 客户端共用），写入都经过它，缓存才不会过期。
public final class CachedTokenStore: TokenStore {
    private struct State {
        var loaded = false
        var credential: Credential?
        /// 每次写入加一；读钥匙串期间有写入时，不用读到的旧值覆盖缓存。
        var version = 0
    }

    private let backing: any TokenStore
    private let state = Mutex(State())

    /// 创建。
    ///
    /// - Parameter backing: 真正的存储（钥匙串）。
    public init(backing: any TokenStore) {
        self.backing = backing
    }

    public func load() async throws -> Credential? {
        let (loaded, credential, version) = state.withLock { ($0.loaded, $0.credential, $0.version) }
        if loaded { return credential }
        let stored = try await backing.load()
        return state.withLock { state in
            guard state.version == version else { return state.credential }
            state.loaded = true
            state.credential = stored
            return stored
        }
    }

    public func save(_ credential: Credential) async throws {
        try await backing.save(credential)
        state.withLock { state in
            state.loaded = true
            state.credential = credential
            state.version += 1
        }
    }

    public func clear() async throws {
        state.withLock { state in
            state.loaded = true
            state.credential = nil
            state.version += 1
        }
        try await backing.clear()
    }
}
