import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation
import os

/// 「记」的生命周期钩子和服务：离线队列、后台上传、录音、时间线。
///
/// 别的功能用 ``pendingCount``（本机待上传的条数，「我」→ 数据显示）。
///
/// - 启动：读出上次没传完的；登录（或从钥匙串恢复登录）后开始上传。
/// - 回到前台、网络恢复：再传一遍。
/// - 退出登录或令牌失效：暂停队列（记录留着，下次登录后继续），录着的音自动保存。
/// - 后台上传的会话（`<bundle id>.capture-upload`）由这里接管系统唤起。
@MainActor
@Observable
final class CaptureFeature: AppFeature {
    static let shared = CaptureFeature()

    /// 本机待上传的条数（含上传中、失败的）。
    private(set) var pendingCount = 0
    /// 本机待上传的记录，新的在上。
    private(set) var pendingItems: [PendingCapture] = []
    /// 记录 ID → 上传进度（0–1）。
    private(set) var uploadProgress: [String: Double] = [:]
    /// 队列暂停了（没登录、401）。
    private(set) var isQueuePaused = true

    /// 时间线。
    let timeline: CaptureTimelineModel
    /// 录音。
    let recorder = AudioRecorder()
    /// 选中、还没保存的附件。
    let attachments = AttachmentDraft()
    /// 轻提示。
    let toast: CaptureToast
    /// 要提示去设置里打开麦克风权限。
    var showsMicrophoneDenied = false

    @ObservationIgnored let queue: CaptureQueue
    @ObservationIgnored private let uploader: BackgroundCaptureUploader
    @ObservationIgnored private let connectivity: CaptureConnectivityMonitor
    @ObservationIgnored private var backgroundCompletion: (() -> Void)?
    @ObservationIgnored private var snapshotVersion = -1
    @ObservationIgnored private var launched = false
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada", category: "capture")

    private init() {
        let environment = AppEnvironment.shared
        let bundleIdentifier = Bundle.main.bundleIdentifier ?? "ai.cicada.sync"
        let toast = CaptureToast()
        self.toast = toast
        // 和相册同步放在同一个目录下（覆盖安装旧版「Cicada 同步」时已经有这个目录），数据库单独一个文件。
        let support = URL.applicationSupportDirectory.appending(path: "CicadaSync", directoryHint: .isDirectory)
        let capturesURL = support.appending(path: "Captures", directoryHint: .isDirectory)
        let files = FileCaptureStore(directory: capturesURL)
        let store: any CaptureStore
        do {
            store = try SQLiteCaptureStore(url: support.appending(path: "captures.sqlite"))
        } catch {
            // 打不开时退回内存数据库：这次还能记、能传，只是 App 结束后没传完的会丢。
            Logger(subsystem: "ai.cicada", category: "capture").fault(
                "打不开待上传数据库：\(String(describing: error), privacy: .public)")
            store = Self.memoryStore()
        }
        uploader = BackgroundCaptureUploader(
            identifier: "\(bundleIdentifier).capture-upload",
            client: environment.api,
            credentials: environment.credentials,
            bodyDirectory: capturesURL.appending(path: "Uploads", directoryHint: .isDirectory)
        )
        connectivity = CaptureConnectivityMonitor()
        queue = CaptureQueue(
            store: store,
            files: files,
            textSender: HTTPCaptureTextSender(client: environment.api),
            uploader: uploader,
            connectivity: connectivity,
            clock: SystemClock(),
            timer: TaskCaptureTimer()
        )
        timeline = CaptureTimelineModel(
            records: environment.records,
            reminders: HTTPReminderUndoGateway(client: environment.api),
            toast: toast
        )

        let queue = queue
        uploader.delegate.setResultHandler { id, token, result in
            await queue.handleUploadResult(id: id, token: token, result: result)
        }
        uploader.delegate.setProgressHandler { id, token, fraction in
            await queue.handleProgress(id: id, token: token, fraction: fraction)
        }
        uploader.delegate.setEventsFinishedHandler {
            Task { @MainActor in CaptureFeature.shared.finishBackgroundEvents() }
        }
        recorder.onAutoStop = { [weak self] recording, reason in
            self?.saveRecording(recording, reason: reason)
        }
        recorder.onNotice = { [weak self] message in
            self?.toast.show(message)
        }
        recorder.onPermissionDenied = { [weak self] in
            self?.showsMicrophoneDenied = true
        }
    }

    // MARK: - AppFeature

    func didFinishLaunching() {
        guard !launched else { return }
        launched = true
        let queue = queue
        Task { [weak self] in
            await queue.setObserver { [weak self] event in
                await self?.receive(event)
            }
            await queue.start()
        }
        watchNetwork()
    }

    func didBecomeActive() async {
        let queue = queue
        Task { await queue.flush() }
        await timeline.refreshLoadedPages()
    }

    func sessionDidStart(_ credential: Credential) async {
        let queue = queue
        // 不等传完：组合根依次通知各功能。
        Task { await queue.resume() }
    }

    func sessionDidEnd(_ reason: SessionEndReason) async {
        recorder.stopForSessionEnd()
        await queue.pause()
        timeline.reset()
        attachments.cancel()
    }

    func handleBackgroundURLSessionEvents(identifier: String, completion: @escaping () -> Void) -> Bool {
        guard identifier == uploader.identifier else { return false }
        // 会话在 init 里已经用同一个标识符重建了，结果会从它的代理回来；交完后调用 completion。
        backgroundCompletion = completion
        return true
    }

    // MARK: - 录入

    /// 记一段文字或链接。写进本机队列成功返回 true（调用方据此清空输入框）。
    func saveText(_ text: String) async -> Bool {
        do {
            try await queue.enqueueText(text)
            return true
        } catch CaptureLocalError.empty {
            return false
        } catch {
            logger.error("保存文字失败：\(String(describing: error), privacy: .public)")
            toast.show("保存失败，请重试")
            return false
        }
    }

    /// 记一个文件。
    ///
    /// - Throws: 写进本机队列失败（提示由调用方给）。
    func saveFile(_ file: NewCaptureFile) async throws {
        try await queue.enqueueFile(file)
    }

    /// 录音「完成」。
    func finishRecording() {
        guard let recording = recorder.finish() else {
            toast.show("录音太短，已丢弃")
            return
        }
        saveRecording(recording, reason: .user)
    }

    /// 重试一条待上传的。
    func retryPending(_ id: String) {
        let queue = queue
        Task { await queue.retry(id: id) }
    }

    /// 删除一条待上传的。
    func removePending(_ id: String) {
        let queue = queue
        Task { await queue.remove(id: id) }
    }

    // MARK: - 内部

    private func saveRecording(_ recording: Recording, reason: RecordingStop) {
        let name = CaptureNaming.recordingFileName(
            at: recording.startedAt, timeZone: AppEnvironment.shared.session.timeZone)
        let file = NewCaptureFile(
            source: recording.url, fileName: name, mimeType: "audio/mp4", caption: nil, takenAt: nil)
        Task {
            do {
                try await queue.enqueueFile(file)
                switch reason {
                case .user, .sessionEnded: toast.show("录音已保存")
                case .limit: toast.show("录音已到 20 分钟，已自动保存")
                case .interruption: toast.show("录音被打断，已自动保存")
                }
            } catch {
                logger.error("保存录音失败：\(String(describing: error), privacy: .public)")
                try? FileManager.default.removeItem(at: recording.url)
                toast.show("录音保存失败：本机存储空间可能不足")
            }
        }
    }

    private func receive(_ event: CaptureEvent) {
        switch event {
        case .changed(let snapshot):
            guard snapshot.version > snapshotVersion else { return }
            snapshotVersion = snapshot.version
            pendingItems = snapshot.items.reversed()
            uploadProgress = snapshot.progress
            isQueuePaused = snapshot.isPaused
            pendingCount = snapshot.items.count
        case .uploaded(_, let record):
            timeline.upsert(record)
        }
    }

    /// 网络恢复（含启动后第一次拿到网络状态）时再传一遍。
    private func watchNetwork() {
        let changes = connectivity.changes
        let queue = queue
        Task {
            var wasOnline = false
            for await online in changes {
                defer { wasOnline = online }
                guard online, !wasOnline else { continue }
                await queue.flush()
            }
        }
    }

    private func finishBackgroundEvents() {
        backgroundCompletion?()
        backgroundCompletion = nil
    }

    private static func memoryStore() -> any CaptureStore {
        do {
            return try SQLiteCaptureStore(url: nil)
        } catch {
            // 内存数据库也打不开时没有别的办法，只能停在这里。
            preconditionFailure("连内存数据库都打不开：\(error)")
        }
    }
}
