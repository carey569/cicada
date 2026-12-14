import CicadaSyncApplication
import CicadaSyncDomain
import Foundation
import Observation
import UIKit

/// 主页面的状态和操作。
@MainActor
@Observable
final class SyncViewModel {
    private(set) var snapshot: SyncSnapshot?
    private(set) var problems: [SyncItem] = []
    private(set) var isWorking = false
    var message: String?

    private let environment: AppEnvironment

    init(environment: AppEnvironment) {
        self.environment = environment
    }

    private var engine: SyncEngine { environment.engine }

    /// 读取最新状态。
    func refresh() async {
        do {
            snapshot = try await engine.snapshot()
        } catch {
            message = "读取同步状态失败：\(error)"
        }
    }

    /// 页面显示期间每 2 秒刷新一次（后台上传的进度不会主动通知界面）。
    func keepRefreshing() async {
        while !Task.isCancelled {
            await refresh()
            try? await Task.sleep(for: .seconds(2))
        }
    }

    /// 打开或关闭自动同步。打开前先申请相册权限。
    func setEnabled(_ enabled: Bool) async {
        do {
            if enabled {
                guard await ensurePhotoAccess() else { return }
                try await engine.setEnabled(true)
                await environment.background.scheduleAll()
                await syncNow()
            } else {
                try await engine.setEnabled(false)
                environment.background.cancelScheduled()
            }
        } catch {
            message = "切换自动同步失败：\(error)"
        }
        await refresh()
    }

    /// 调试开关「只同步最近 20 张」。
    func setRecentOnly(_ recentOnly: Bool) async {
        do {
            try await engine.setRecentOnly(recentOnly)
        } catch {
            message = "保存设置失败：\(error)"
        }
        await refresh()
    }

    /// 「现在同步」：优先交给系统在后台继续跑；系统不接受时在前台同步一轮。
    func syncNow() async {
        isWorking = true
        defer { isWorking = false }
        if await environment.background.startContinuedSync() {
            return
        }
        _ = await engine.run(mode: .untilIdle)
        await refresh()
    }

    /// 登录设备。
    ///
    /// - Returns: 成功返回 true。
    func signIn(server: String, password: String, deviceName: String) async -> Bool {
        guard let url = URL(string: server.trimmingCharacters(in: .whitespacesAndNewlines)) else {
            message = "服务器地址不对"
            return false
        }
        isWorking = true
        defer { isWorking = false }
        do {
            try await engine.signIn(server: url, password: password, deviceName: deviceName)
            await refresh()
            return true
        } catch {
            message = Self.describe(error)
            return false
        }
    }

    /// 退出登录。
    func signOut() async {
        do {
            try await engine.signOut()
        } catch {
            message = "退出登录失败：\(error)"
        }
        await refresh()
    }

    /// 读取失败和跳过的照片。
    func loadProblems() async {
        problems = (try? await engine.problems()) ?? []
    }

    /// 重试失败的照片。
    func retryFailed() async {
        do {
            let count = try await engine.retryFailed()
            message = count > 0 ? "已重新排队 \(count) 张" : nil
            await loadProblems()
            await syncNow()
        } catch {
            message = "重试失败：\(error)"
        }
    }

    /// 申请相册权限；拒绝过的打开系统设置。
    func ensurePhotoAccess() async -> Bool {
        switch await environment.photos.access() {
        case .full, .limited:
            return true
        case .notDetermined:
            let granted = await environment.photos.requestAccess().canRead
            if !granted { message = "没有相册权限，无法同步" }
            return granted
        case .denied:
            message = "相册权限被关闭了，请在「设置」里允许 Cicada 同步访问所有照片"
            if let url = URL(string: UIApplication.openSettingsURLString) {
                await UIApplication.shared.open(url)
            }
            return false
        }
    }

    // MARK: - 文案

    static func describe(_ error: any Error) -> String {
        switch error {
        case SyncEngineError.invalidServer:
            return "服务器地址必须以 https:// 开头"
        case CicadaAPIError.loginFailed:
            return "密码不正确"
        case CicadaAPIError.throttled(let retryAfter):
            return retryAfter.map { "尝试次数太多，请 \($0) 秒后再试" } ?? "尝试次数太多，请稍后再试"
        case CicadaAPIError.passwordNotSet:
            return "服务器还没有设置登录密码"
        case CicadaAPIError.transport(let reason):
            return "连不上服务器：\(reason)"
        case CicadaAPIError.server(_, let code, let message):
            return "服务器返回错误：\(message)（\(code)）"
        default:
            return "登录失败：\(error)"
        }
    }

    static func describe(_ phase: SyncPhase) -> String {
        switch phase {
        case .notSignedIn: "未登录"
        case .needsReauth: "需要重新登录"
        case .noPhotoAccess: "没有相册权限"
        case .paused: "已暂停"
        case .waitingForWiFi: "等待 Wi-Fi"
        case .syncing: "正在同步"
        case .uploading: "正在后台上传"
        case .queued: "等待下次同步"
        case .upToDate: "已全部同步"
        }
    }
}
