import CicadaDomain
import Foundation
import os

/// 会话用例的错误。
public enum SessionError: Error, Equatable {
    /// 服务器地址不对：必须是 https（本机调试可以用 http://localhost）。
    case invalidServer
}

/// 登录、退出、令牌失效、读用户时区。
///
/// 凭据只有一条，存在钥匙串里（``TokenStore``），App 的请求和相册同步都用它。
/// 登录状态变化时通知 ``SessionListener``（相册同步引擎）。界面状态由 App 里的 `SessionStore` 维护。
public actor SessionService {
    /// 设备名最长多少个字符（和服务器一致）。
    public static let maxDeviceNameLength = 64

    private let gateway: any SessionGateway
    private let tokens: any TokenStore
    private let listeners: [any SessionListener]
    private let logger = Logger(subsystem: "ai.cicada", category: "session")

    /// 创建。
    ///
    /// - Parameters:
    ///   - gateway: 登录接口。
    ///   - tokens: 凭据存储（App 里是 ``CachedTokenStore`` 包着钥匙串）。
    ///   - listeners: 登录状态变化时要通知的。
    public init(gateway: any SessionGateway, tokens: any TokenStore, listeners: [any SessionListener] = []) {
        self.gateway = gateway
        self.tokens = tokens
        self.listeners = listeners
    }

    /// 启动时：钥匙串里的凭据；没有时返回 nil。
    ///
    /// - Throws: 钥匙串读不出来（比如开机后还没解锁过，系统就在后台唤起了 App）。调用方应当稍后再试，
    ///   不要当成没登录。
    public func restore() async throws -> Credential? {
        do {
            return try await tokens.load()
        } catch {
            logger.error("读取登录凭据失败：\(String(describing: error), privacy: .public)")
            throw error
        }
    }

    /// 用网页版的登录密码换一个 `app` 权限的设备令牌，存进钥匙串。
    ///
    /// - Parameters:
    ///   - server: 用户填的服务器地址（会去掉路径、转小写）。
    ///   - password: 登录密码。
    ///   - deviceName: 设备名（手机名），超长截断，空的用「iPhone」。
    /// - Throws: ``SessionError/invalidServer``、``APIError``（密码不正确、尝试太频繁、没设置密码、网络错误等）。
    @discardableResult
    public func signIn(server: String, password: String, deviceName: String) async throws -> Credential {
        let url = try Self.normalizedServer(server)
        let trimmed = deviceName.trimmingCharacters(in: .whitespacesAndNewlines)
        let name = String((trimmed.isEmpty ? "iPhone" : trimmed).prefix(Self.maxDeviceNameLength))
        let credential = try await gateway.registerDevice(server: url, password: password, name: name)
        try await tokens.save(credential)
        logger.info("已登录设备 \(credential.deviceId, privacy: .public)")
        for listener in listeners {
            await listener.sessionIsActive(credential)
        }
        return credential
    }

    /// 向服务器确认登录状态并取用户时区（`GET /auth/me`）。成功时通知监听者令牌有效。
    ///
    /// - Throws: ``APIError``；401 表示令牌失效（HTTP 客户端会另外通知 App 回到登录页）。
    public func refresh() async throws -> SessionInfo {
        let info = try await gateway.currentSession()
        if let credential = try? await tokens.load() {
            for listener in listeners {
                await listener.sessionIsActive(credential)
            }
        }
        return info
    }

    /// 退出登录：通知服务器撤销令牌（失败也继续，比如没网），删掉钥匙串里的凭据。
    public func signOut() async {
        let credential = try? await tokens.load()
        if credential != nil {
            do {
                try await gateway.logout()
            } catch {
                logger.notice("通知服务器退出登录失败，只在本机退出：\(String(describing: error), privacy: .public)")
            }
        }
        await end(credential)
        logger.info("已退出登录")
    }

    /// 令牌失效（某个请求得到 401）。只有失效的正是当前令牌时才退出，避免重新登录后被旧请求的 401 踢出。
    ///
    /// - Parameter token: 得到 401 的请求用的令牌。
    /// - Returns: 是否因此退出了登录。
    @discardableResult
    public func expire(token: String) async -> Bool {
        guard let credential = try? await tokens.load(), credential.token == token else { return false }
        logger.notice("设备令牌失效，退出登录")
        await end(credential)
        return true
    }

    private func end(_ credential: Credential?) async {
        do {
            try await tokens.clear()
        } catch {
            logger.error("删除登录凭据失败：\(String(describing: error), privacy: .public)")
        }
        guard let credential else { return }
        for listener in listeners {
            await listener.sessionDidEnd(credential)
        }
    }

    /// 规范服务器地址：只留 scheme、host（小写）、port；必须是 https，本机调试可以用 http://localhost。
    ///
    /// 没写 scheme 时按 https 处理（用户常常只填域名）。
    public static func normalizedServer(_ text: String) throws -> URL {
        var trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty, !trimmed.contains("://") {
            trimmed = "https://" + trimmed
        }
        guard var components = URLComponents(string: trimmed),
            let scheme = components.scheme?.lowercased(),
            let host = components.host, !host.isEmpty
        else { throw SessionError.invalidServer }
        let isLocal = host == "localhost" || host == "127.0.0.1"
        guard scheme == "https" || (scheme == "http" && isLocal) else { throw SessionError.invalidServer }
        components.scheme = scheme
        components.host = host.lowercased()
        components.path = ""
        components.query = nil
        components.fragment = nil
        components.user = nil
        components.password = nil
        guard let normalized = components.url else { throw SessionError.invalidServer }
        return normalized
    }
}
