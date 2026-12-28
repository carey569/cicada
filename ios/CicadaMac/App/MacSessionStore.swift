import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// macOS 登录会话状态。
@MainActor
@Observable
final class MacSessionStore {
    enum State: Equatable {
        case loading
        case signedOut(notice: String?)
        case signedIn(Credential)
    }

    static let defaultServer = "https://cicada.agentai.ac.cn"
    private static let lastServerKey = "mac.session.lastServer"

    private(set) var state: State = .loading
    private(set) var timeZone: TimeZone = .current

    var lastServer: String {
        get { defaults.string(forKey: Self.lastServerKey) ?? Self.defaultServer }
        set { defaults.set(newValue, forKey: Self.lastServerKey) }
    }

    var isSignedIn: Bool {
        if case .signedIn = state { return true }
        return false
    }

    var credential: Credential? {
        if case .signedIn(let cred) = state { return cred }
        return nil
    }

    @ObservationIgnored var onSignedIn: (() -> Void)?
    @ObservationIgnored var onSignedOut: (() -> Void)?

    @ObservationIgnored private let service: SessionService
    @ObservationIgnored private let defaults: UserDefaults

    init(service: SessionService, defaults: UserDefaults = .standard) {
        self.service = service
        self.defaults = defaults
    }

    func restore() async {
        do {
            if let credential = try await service.restore() {
                state = .signedIn(credential)
                lastServer = credential.server.absoluteString
                onSignedIn?()
                await refresh()
            } else {
                state = .signedOut(notice: nil)
            }
        } catch {
            state = .signedOut(notice: "读取本地登录凭据失败，请重新登录")
        }
    }

    func signIn(server: String, password: String, deviceName: String) async throws {
        let name = deviceName.trimmingCharacters(in: .whitespacesAndNewlines)
        let fallbackName = Host.current().localizedName ?? "Mac"
        let credential = try await service.signIn(
            server: server,
            password: password,
            deviceName: name.isEmpty ? fallbackName : name
        )
        lastServer = credential.server.absoluteString
        state = .signedIn(credential)
        onSignedIn?()
        await refresh()
    }

    func refresh() async {
        guard isSignedIn else { return }
        if let info = try? await service.refresh(), let tz = info.timeZone {
            timeZone = tz
        }
    }

    func signOut() async {
        await service.signOut()
        state = .signedOut(notice: nil)
        onSignedOut?()
    }

    func handleUnauthorized(token: String) async {
        let expired = await service.expire(token: token)
        guard expired else { return }
        state = .signedOut(notice: "登录状态已失效，请重新登录")
        onSignedOut?()
    }
}
