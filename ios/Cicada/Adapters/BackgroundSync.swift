@preconcurrency import BackgroundTasks
import CicadaApplication
import Foundation
import os

/// 系统后台任务：
///
/// - `BGAppRefreshTask`：白天偶尔被唤醒约 30 秒，增量扫描并交几张上传。
/// - `BGProcessingTask`：一般在夜里充电、连着 Wi-Fi 时运行，一直导出直到系统叫停；历史照片主要靠它。
/// - `BGContinuedProcessingTask`（iOS 26）：用户点「现在同步」后，切到后台也继续导出和上传，系统显示进度。
@MainActor
final class BackgroundSync {
    private let engine: SyncEngine
    private let refreshID: String
    private let processingID: String
    private let continuedID: String
    private let logger = Logger(subsystem: "ai.cicada", category: "background")

    init(engine: SyncEngine, bundleIdentifier: String) {
        self.engine = engine
        refreshID = "\(bundleIdentifier).refresh"
        processingID = "\(bundleIdentifier).processing"
        continuedID = "\(bundleIdentifier).continued"
    }

    /// 登记任务处理函数；必须在 `application(_:didFinishLaunchingWithOptions:)` 返回前调用。
    func register() {
        let scheduler = BGTaskScheduler.shared
        let engine = engine
        let registeredRefresh = scheduler.register(forTaskWithIdentifier: refreshID, using: nil) { task in
            Self.runRefresh(TaskHandle(task), engine: engine)
            Task { @MainActor in await self.scheduleRefresh() }
        }
        let registeredProcessing = scheduler.register(forTaskWithIdentifier: processingID, using: nil) { task in
            Self.run(TaskHandle(task), engine: engine, mode: .drain, progress: false)
            Task { @MainActor in await self.scheduleProcessing() }
        }
        let registeredContinued = scheduler.register(forTaskWithIdentifier: continuedID, using: nil) { task in
            Self.run(TaskHandle(task), engine: engine, mode: .drain, progress: true)
        }
        if !(registeredRefresh && registeredProcessing && registeredContinued) {
            logger.error("后台任务登记失败，检查 Info.plist 的 BGTaskSchedulerPermittedIdentifiers")
        }
    }

    /// 预约后台刷新和后台处理（打开自动同步、每次后台任务跑完后）。
    func scheduleAll() async {
        await scheduleRefresh()
        await scheduleProcessing()
    }

    /// 取消预约（关闭自动同步时）。
    func cancelScheduled() {
        BGTaskScheduler.shared.cancel(taskRequestWithIdentifier: refreshID)
        BGTaskScheduler.shared.cancel(taskRequestWithIdentifier: processingID)
    }

    /// 用户点「现在同步」：提交一个可以在后台继续的任务。
    ///
    /// 已经有一个在跑时系统会拒绝，调用方改为在前台同步，引擎发现已有同步在跑会直接返回，不会重复导出。
    ///
    /// - Returns: 系统接受了返回 true；不接受（系统忙、不支持）时返回 false，调用方改为在前台同步。
    func startContinuedSync() async -> Bool {
        let request = BGContinuedProcessingTaskRequest(
            identifier: continuedID,
            title: "正在同步照片",
            subtitle: "准备中…"
        )
        request.strategy = .fail
        return await submit(request)
    }

    private func scheduleRefresh() async {
        let photoSyncOn = (try? await engine.settings().enabled) == true
        let reminderNotificationsOn =
            AppEnvironment.shared.session.isSignedIn && RemindersFeature.shared.notifications.isEnabled
        guard photoSyncOn || reminderNotificationsOn else { return }
        let request = BGAppRefreshTaskRequest(identifier: refreshID)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 30 * 60)
        await submit(request)
    }

    private func scheduleProcessing() async {
        guard (try? await engine.settings().enabled) == true else { return }
        let request = BGProcessingTaskRequest(identifier: processingID)
        request.requiresNetworkConnectivity = true
        request.requiresExternalPower = false
        await submit(request)
    }

    @discardableResult
    private func submit(_ request: BGTaskRequest) async -> Bool {
        do {
            if #available(iOS 27, *) {
                try await BGTaskScheduler.shared.submitTaskRequest(request)
            } else {
                try BGTaskScheduler.shared.submit(request)
            }
            return true
        } catch {
            logger.error("提交后台任务 \(request.identifier, privacy: .public) 失败：\(error, privacy: .public)")
            return false
        }
    }

    /// 后台刷新：同步提醒本地通知，并在开启相册自动同步时增量扫描上传。
    private nonisolated static func runRefresh(_ handle: TaskHandle, engine: SyncEngine) {
        let work = Task {
            await RemindersFeature.shared.notifications.sync(askingPermission: false)
            if (try? await engine.settings().enabled) == true {
                let result = await engine.run(mode: .untilIdle)
                handle.complete(success: result != .cancelled)
            } else {
                handle.complete(success: true)
            }
        }
        handle.task.expirationHandler = { work.cancel() }
    }

    /// 在后台任务里跑一次同步；系统叫停时取消。
    private nonisolated static func run(_ handle: TaskHandle, engine: SyncEngine, mode: SyncMode, progress: Bool) {
        let work = Task {
            let result: SyncRunResult
            if progress {
                result = await engine.run(mode: mode) { snapshot in handle.report(snapshot) }
            } else {
                result = await engine.run(mode: mode)
            }
            handle.complete(success: result != .cancelled)
        }
        handle.task.expirationHandler = { work.cancel() }
    }
}

/// 把系统交来的 `BGTask` 带进并发代码。
///
/// `BGTask` 不是 `Sendable`，但它的方法可以在任意线程调用（系统在后台队列上交给我们），所以标成 `@unchecked`。
private final class TaskHandle: @unchecked Sendable {
    let task: BGTask

    init(_ task: BGTask) {
        self.task = task
    }

    func complete(success: Bool) {
        task.setTaskCompleted(success: success)
    }

    /// 更新系统显示的进度（只有 `BGContinuedProcessingTask` 有进度）。
    func report(_ snapshot: SyncSnapshot) {
        guard let continued = task as? BGContinuedProcessingTask else { return }
        continued.progress.totalUnitCount = Int64(max(snapshot.total - snapshot.skipped, 1))
        continued.progress.completedUnitCount = Int64(snapshot.done)
        continued.updateTitle("正在同步照片", subtitle: "已同步 \(snapshot.done) / \(snapshot.total - snapshot.skipped) 张")
    }
}
