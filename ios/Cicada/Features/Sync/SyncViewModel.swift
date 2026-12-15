import CicadaApplication
import CicadaDomain
import Foundation
import Observation
import UIKit

/// 相册同步页的状态和操作。登录、退出由 `SessionStore` 负责，这里只管同步。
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
                await refresh()
                await environment.photoSyncReporter.reportIfNeeded()
                await syncNow()
            } else {
                try await engine.setEnabled(false)
                environment.background.cancelScheduled()
                await environment.photoSyncReporter.reportIfNeeded()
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
            message = "相册权限被关闭了，请在「设置」里允许 Cicada 访问所有照片"
            if let url = URL(string: UIApplication.openSettingsURLString) {
                await UIApplication.shared.open(url)
            }
            return false
        }
    }

    // MARK: - 文案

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
