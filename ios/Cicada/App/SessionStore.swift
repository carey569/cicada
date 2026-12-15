import CicadaAdapters
import CicadaApplication
import Foundation
import Observation
import UIKit
import os

/// 为什么退出了登录。
enum SessionEndReason: Sendable, Equatable {
    /// 用户在「我」页退出。
    case signedOut
    /// 令牌失效（被撤销、30 天没用、改了密码、旧版只能同步照片的令牌）。
    case expired
}

/// 登录状态（界面用）：根视图据此在登录页和标签页之间切换。
///
/// 任何请求得到 401（含相册同步）都会走到 ``handleUnauthorized(_:)``，回到登录页；功能代码不用自己处理 401。
/// 用户时区来自 `GET /auth/me`，存在本机，离线启动时也能用；取不到时用手机时区。
@MainActor
@Observable
final class SessionStore {
    /// 登录状态。
    enum Phase: Equatable {
        /// 启动时正在读钥匙串（只有几毫秒）。
        case restoring
        /// 没登录。
        case signedOut
        /// 已登录。
        case signedIn(Credential)
    }

    /// 当前状态。
    private(set) var phase: Phase = .restoring
    /// 上次为什么退出（登录页据此提示「登录已失效」）。
    private(set) var endReason: SessionEndReason?
    /// 用户时区（显示时间都用它）。
    private(set) var timeZone: TimeZone
    /// 上次登录的服务器（登录页默认填它）。
    private(set) var lastServer: String?

    /// 登录成功或启动时恢复了登录（组合根设置）。
    @ObservationIgnored var onStart: ((Credential) async -> Void)?
    /// 退出登录或令牌失效（组合根设置）。
    @ObservationIgnored var onEnd: ((SessionEndReason) async -> Void)?

    @ObservationIgnored private let service: SessionService
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private var isRefreshing = false
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada", category: "session")

    private enum Keys {
        static let timeZone = "session.timeZone"
        static let lastServer = "session.lastServer"
    }

    init(service: SessionService, defaults: UserDefaults = .standard) {
        self.service = service
        self.defaults = defaults
        timeZone = defaults.string(forKey: Keys.timeZone).flatMap(TimeZone.init(identifier:)) ?? .current
        lastServer = defaults.string(forKey: Keys.lastServer)
    }

    /// 当前凭据；没登录时为 nil。
    var credential: Credential? {
        guard case .signedIn(let credential) = phase else { return nil }
        return credential
    }

    /// 已登录。
    var isSignedIn: Bool { credential != nil }

    /// 启动时：钥匙串里有凭据就直接进入，然后在后台向服务器确认（没网时照样进入）。
    ///
    /// 钥匙串读不出来时（开机后还没解锁就被后台唤起）保持 ``Phase/restoring``，回到前台时再试。
    func restore() async {
        guard phase == .restoring else { return }
        let restored: Credential?
        do {
            restored = try await service.restore()
        } catch {
            return
        }
        guard phase == .restoring else { return }
        guard let credential = restored else {
            phase = .signedOut
            return
        }
        phase = .signedIn(credential)
        await onStart?(credential)
        await refresh()
    }

    /// 登录。设备名用手机名。
    ///
    /// - Throws: `SessionError.invalidServer`、`APIError`；用 `ErrorMessages.message(for:)` 转成提示。
    func signIn(server: String, password: String) async throws {
        let credential = try await service.signIn(
            server: server,
            password: password,
            deviceName: UIDevice.current.name
        )
        lastServer = credential.server.absoluteString
        defaults.set(lastServer, forKey: Keys.lastServer)
        endReason = nil
        phase = .signedIn(credential)
        await onStart?(credential)
        await refresh()
    }

    /// 退出登录：通知服务器撤销令牌（没网时只在本机退出），删掉钥匙串里的凭据。
    func signOut() async {
        guard isSignedIn else { return }
        await service.signOut()
        phase = .signedOut
        endReason = .signedOut
        await onEnd?(.signedOut)
    }

    /// 某个请求得到 401。只有失效的是当前令牌时才回到登录页。
    func handleUnauthorized(_ credential: Credential) async {
        guard self.credential?.token == credential.token else { return }
        phase = .signedOut
        endReason = .expired
        await service.expire(token: credential.token)
        await onEnd?(.expired)
    }

    /// 回到前台：启动时没读出钥匙串的再读一次；已登录的向服务器确认。
    func resume() async {
        if phase == .restoring {
            await restore()
        } else {
            await refresh()
        }
    }

    /// 向服务器确认登录状态，更新用户时区。没网时什么都不做；401 由 HTTP 客户端通知 ``handleUnauthorized(_:)``。
    func refresh() async {
        guard isSignedIn, !isRefreshing else { return }
        isRefreshing = true
        defer { isRefreshing = false }
        do {
            let info = try await service.refresh()
            guard let zone = info.timeZone else { return }
            timeZone = zone
            defaults.set(zone.identifier, forKey: Keys.timeZone)
        } catch {
            logger.notice("确认登录状态失败：\(String(describing: error), privacy: .public)")
        }
    }
}
