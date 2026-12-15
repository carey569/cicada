import CicadaDomain
import Foundation
import os

/// 「记」的离线队列：所有录入先写进本机，再按记下时间一条条上传（和网页版的离线队列一致）。
///
/// - **一次传一条**：文字直接发请求，等结果；文件交给系统后台上传，等结果回来（``handleUploadResult(id:token:result:)``）
///   再传下一条。退避中的、失败的跳过，后面到期的先传。
/// - **失败**：网络错误、超时、5xx 等按 2 秒、4 秒……最长 5 分钟退避，一直重试；不可重试的错误码标为失败；
///   401 时整个队列暂停（会话同时回到登录页），登录后 ``resume()`` 继续。
/// - **成功**：先发出 ``CaptureEvent/uploaded(_:_:)``，再从队列和磁盘上删掉。
/// - **幂等**：每条记录的幂等键在录入时生成、重试时不变，所以重复上传服务器也只建一条。
/// - **触发**：启动（登录后 ``resume()``）、回到前台、网络恢复、新录入、退避到时、后台上传完成，都调用 ``flush()``。
///
/// 刚创建时是暂停的，登录后由 ``resume()`` 开始。
public actor CaptureQueue {
    /// 接收事件（在队列里依次 `await`，可以切到主线程更新界面）。
    public typealias Observer = @Sendable (CaptureEvent) async -> Void

    /// 失败怎么处理。
    enum FailureKind: Equatable {
        /// 被打断（取消）：回到待上传，不算次数。
        case interrupted
        /// 401：暂停队列，等登录。
        case unauthorized
        /// 其它：按错误码决定退避还是标为失败。
        case failure(code: String)
    }

    private let store: any CaptureStore
    private let files: any CaptureFileStore
    private let textSender: any CaptureTextSender
    private let uploader: any CaptureFileUploader
    private let connectivity: any CaptureConnectivity
    private let clock: any SyncClock
    private let timer: any CaptureTimer
    private let policy: CaptureRetryPolicy
    private let makeID: @Sendable () -> String
    private let logger = Logger(subsystem: "ai.cicada", category: "capture")

    private var items: [PendingCapture] = []
    private var progress: [String: Double] = [:]
    private var paused = true
    private var version = 0
    private var observer: Observer?
    private var loadTask: Task<Void, Never>?
    private var drainTask: Task<Void, Never>?
    private var rerun = false
    private var textUpload: (id: String, task: Task<RecordItem, any Error>)?

    /// 创建。
    ///
    /// - Parameters:
    ///   - store: 本机存储。
    ///   - files: 待上传文件的目录。
    ///   - textSender: 文字记录的上传。
    ///   - uploader: 文件的后台上传。
    ///   - connectivity: 网络状态（没网时不开始上传）。
    ///   - clock: 时钟。
    ///   - timer: 退避到时叫醒队列。
    ///   - policy: 退避规则。
    ///   - makeID: 生成本地 ID 和幂等键（默认小写 UUID，36 位）。
    public init(
        store: any CaptureStore,
        files: any CaptureFileStore,
        textSender: any CaptureTextSender,
        uploader: any CaptureFileUploader,
        connectivity: any CaptureConnectivity,
        clock: any SyncClock,
        timer: any CaptureTimer,
        policy: CaptureRetryPolicy = .standard,
        makeID: @escaping @Sendable () -> String = { UUID().uuidString.lowercased() }
    ) {
        self.store = store
        self.files = files
        self.textSender = textSender
        self.uploader = uploader
        self.connectivity = connectivity
        self.clock = clock
        self.timer = timer
        self.policy = policy
        self.makeID = makeID
    }

    /// 设置事件接收方。
    public func setObserver(_ observer: Observer?) {
        self.observer = observer
    }

    // MARK: - 查询

    /// 当前状态。
    public func snapshot() async -> CaptureSnapshot {
        await load()
        return makeSnapshot()
    }

    // MARK: - 生命周期

    /// 启动：读出上次没传完的（上次停在上传中、系统里也没有在传的，当作待上传）。可以重复调用。
    public func start() async {
        await load()
    }

    /// 登录后：继续上传。
    public func resume() async {
        await load()
        if paused {
            paused = false
            await emit()
        }
        await flush()
    }

    /// 退出登录或令牌失效：暂停，取消正在进行的上传（记录留在队列里，登录后继续）。
    public func pause() async {
        await load()
        paused = true
        timer.cancel()
        textUpload?.task.cancel()
        await uploader.cancelAll()
        for item in items where item.status == .uploading {
            var interrupted = item
            try? interrupted.markInterrupted()
            await update(interrupted)
        }
        progress = [:]
        await emit()
    }

    // MARK: - 录入和操作

    /// 记一段文字或链接：写进本机队列，马上尝试上传。
    ///
    /// - Throws: ``CaptureLocalError/empty``（只有空白）、存储错误。
    @discardableResult
    public func enqueueText(_ text: String) async throws -> PendingCapture {
        await load()
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { throw CaptureLocalError.empty }
        let item = PendingCapture.new(
            id: makeID(),
            idempotencyKey: makeID(),
            content: .text(trimmed),
            capturedAt: clock.now()
        )
        try await store.insert(item)
        insert(item)
        await emit()
        kick()
        return item
    }

    /// 记一个文件：把临时文件移进队列的目录，写进本机队列，马上尝试上传。
    ///
    /// - Throws: ``CaptureLocalError/fileTooLarge``（超过 50 MB）、文件或存储错误。
    @discardableResult
    public func enqueueFile(_ file: NewCaptureFile) async throws -> PendingCapture {
        await load()
        let id = makeID()
        let ext = (file.fileName as NSString).pathExtension.lowercased()
        let storedName = ext.isEmpty ? id : "\(id).\(ext)"
        let size = try files.adopt(file.source, as: storedName)
        guard size <= CaptureLimits.maxFileBytes else {
            files.remove(storedName)
            throw CaptureLocalError.fileTooLarge
        }
        let caption = file.caption?.trimmingCharacters(in: .whitespacesAndNewlines)
        let captured = CaptureFile(
            storedName: storedName,
            uploadName: file.fileName,
            mimeType: file.mimeType,
            byteCount: size,
            takenAt: file.takenAt
        )
        let item = PendingCapture.new(
            id: id,
            idempotencyKey: makeID(),
            content: .file(captured, caption: caption?.isEmpty == false ? caption : nil),
            capturedAt: clock.now()
        )
        do {
            try await store.insert(item)
        } catch {
            files.remove(storedName)
            throw error
        }
        insert(item)
        await emit()
        kick()
        return item
    }

    /// 用户点「重试」：失败的、退避中的马上重新排队。
    public func retry(id: String) async {
        await load()
        guard var item = items.first(where: { $0.id == id }) else { return }
        do {
            try item.resetForRetry()
        } catch {
            return
        }
        await update(item)
        await emit()
        kick()
    }

    /// 删除一条（正在上传的先取消），连同本机的文件。
    public func remove(id: String) async {
        await load()
        guard let item = items.first(where: { $0.id == id }) else { return }
        let wasUploading = item.status == .uploading
        if textUpload?.id == id {
            textUpload?.task.cancel()
        }
        if wasUploading, item.file != nil {
            await uploader.cancel(id: id)
        }
        items.removeAll { $0.id == id }
        progress[id] = nil
        do {
            try await store.delete(id: id)
        } catch {
            logger.error("删除待上传记录失败：\(String(describing: error), privacy: .public)")
        }
        if let file = item.file {
            files.remove(file.storedName)
        }
        await emit()
        if wasUploading { kick() }
    }

    /// 按顺序上传到期的记录。已经在上传时，等这一轮结束后再看一遍。
    public func flush() async {
        await load()
        if let drainTask {
            rerun = true
            await drainTask.value
            return
        }
        let task = Task { await drainLoop() }
        drainTask = task
        await task.value
    }

    // MARK: - 后台上传的回报

    /// 系统后台上传有了结果（可能在 App 重启之后才回来）。
    ///
    /// - Parameters:
    ///   - id: 记录 ID。
    ///   - token: 开始上传时的标记；和记录当前的对不上的失败结果是过期的，丢掉。成功的结果总是采用。
    ///   - result: 结果。
    public func handleUploadResult(id: String, token: String, result: CaptureUploadResult) async {
        await load()
        await apply(id: id, token: token, result: result)
        await flush()
    }

    /// 后台上传的进度（0–1）。
    public func handleProgress(id: String, token: String, fraction: Double) async {
        guard let item = items.first(where: { $0.id == id }), item.status == .uploading, item.uploadToken == token
        else { return }
        progress[id] = min(max(fraction, 0), 1)
        await emit()
    }

    // MARK: - 内部：读出

    private func load() async {
        if let loadTask {
            await loadTask.value
            return
        }
        let task = Task { await performLoad() }
        loadTask = task
        await task.value
    }

    private func performLoad() async {
        let stored: [PendingCapture]
        do {
            stored = try await store.all()
        } catch {
            // 读不出来时不清理文件，免得把还没传的删掉。
            logger.fault("读不出待上传记录：\(String(describing: error), privacy: .public)")
            await emit()
            return
        }
        let active = await uploader.activeUploadIDs()
        await uploader.removeLeftovers(keeping: active)
        var restored: [PendingCapture] = []
        for var item in stored {
            if item.status == .done {
                try? await store.delete(id: item.id)
                continue
            }
            if item.status == .uploading, !active.contains(item.id) {
                try? item.markInterrupted()
                try? await store.save(item)
            }
            restored.append(item)
        }
        for item in restored {
            insert(item)
        }
        let referenced = Set(items.compactMap { $0.file?.storedName })
        for name in files.names() where !referenced.contains(name) {
            files.remove(name)
        }
        logger.info("待上传 \(self.items.count) 条")
        await emit()
    }

    // MARK: - 内部：上传

    private func drainLoop() async {
        var skipped = Set<String>()
        repeat {
            rerun = false
            await reconcileFileUploads()
            while let next = nextDue(excluding: skipped) {
                guard await connectivity.isOnline() else { break }
                await upload(id: next.id)
                // 传完还是到期的（被打断了）：这一轮不再传它，免得反复重来，等下一次触发。
                if let after = items.first(where: { $0.id == next.id }), after.isDue(at: clock.now()) {
                    skipped.insert(next.id)
                }
            }
        } while rerun
        drainTask = nil
        scheduleTimer()
    }

    /// 下一条该传的：没暂停、没有文件在上传（一次一条）、到期，按记下时间。
    private func nextDue(excluding skipped: Set<String>) -> PendingCapture? {
        guard !paused, !items.contains(where: { $0.status == .uploading }) else { return nil }
        let now = clock.now()
        return items.first { $0.isDue(at: now) && !skipped.contains($0.id) }
    }

    private func upload(id: String) async {
        guard !paused, var item = items.first(where: { $0.id == id }), item.isDue(at: clock.now()) else { return }
        do {
            try item.markUploading()
        } catch {
            return
        }
        progress[id] = 0
        await update(item)
        await emit()
        let token = item.uploadToken
        switch item.content {
        case .text(let text):
            let sender = textSender
            let capturedAt = item.capturedAt
            let key = item.idempotencyKey
            let task = Task<RecordItem, any Error> {
                try await sender.send(text: text, capturedAt: capturedAt, idempotencyKey: key)
            }
            textUpload = (id, task)
            let result: CaptureUploadResult
            do {
                result = .created(try await task.value)
            } catch {
                result = .failed(error)
            }
            if textUpload?.id == id { textUpload = nil }
            await apply(id: id, token: token, result: result)
        case .file(let file, _):
            guard files.exists(file.storedName) else {
                await apply(id: id, token: token, result: .failed(CaptureLocalError.fileMissing))
                return
            }
            do {
                try await uploader.startUpload(item, fileURL: files.url(for: file.storedName), token: token)
            } catch {
                await apply(id: id, token: token, result: .failed(error))
            }
        }
    }

    /// 标成上传中、系统里却没有在传的文件（结果丢了）回到待上传。
    private func reconcileFileUploads() async {
        let inFlight = items.filter { $0.status == .uploading && $0.file != nil }
        guard !inFlight.isEmpty else { return }
        let active = await uploader.activeUploadIDs()
        var changed = false
        for stale in inFlight where !active.contains(stale.id) {
            guard var item = items.first(where: { $0.id == stale.id }), item.status == .uploading,
                item.uploadToken == stale.uploadToken
            else { continue }
            try? item.markInterrupted()
            progress[item.id] = nil
            await update(item)
            changed = true
            logger.notice("上传 \(item.id, privacy: .public) 不在系统里了，重新排队")
        }
        if changed { await emit() }
    }

    private func apply(id: String, token: String, result: CaptureUploadResult) async {
        guard var item = items.first(where: { $0.id == id }) else { return }
        switch result {
        case .created(let record):
            // 重启后重新排队、又开始了一次上传时，旧的那次先成功了：取消新的。
            let superseded = item.status == .uploading && item.uploadToken != token
            do {
                try item.markDone(recordId: record.id)
            } catch {
                return
            }
            progress[id] = nil
            await observer?(.uploaded(item, record))
            items.removeAll { $0.id == id }
            if superseded {
                await uploader.cancel(id: id)
            }
            do {
                try await store.delete(id: id)
            } catch {
                logger.error("删除已上传的记录失败：\(String(describing: error), privacy: .public)")
            }
            if let file = item.file {
                files.remove(file.storedName)
            }
            logger.info("已上传 \(id, privacy: .public) → 记录 \(record.id, privacy: .public)")
            await emit()
        case .failed(let error):
            // 过期的结果（重新排队之前的那次上传）不管。
            guard item.status == .uploading, item.uploadToken == token else { return }
            progress[id] = nil
            switch Self.classify(error) {
            case .interrupted:
                try? item.markInterrupted()
            case .unauthorized:
                try? item.markNeedsLogin()
                paused = true
                timer.cancel()
            case .failure(let code):
                try? item.recordFailure(code: code, now: clock.now(), policy: policy)
                logger.notice("上传 \(id, privacy: .public) 失败：\(code, privacy: .public)")
            }
            await update(item)
            await emit()
        }
    }

    /// 错误归类。
    static func classify(_ error: any Error) -> FailureKind {
        switch error {
        case is CancellationError:
            return .interrupted
        case let apiError as APIError:
            return apiError.isUnauthorized ? .unauthorized : .failure(code: apiError.code)
        case CaptureLocalError.fileMissing:
            return .failure(code: CaptureErrorCode.localFileMissing)
        default:
            return .failure(code: CaptureErrorCode.localError)
        }
    }

    // MARK: - 内部：小工具

    /// 退避中的记录到点后自动再试。已经到期但传不了的（没网、有文件在传）等网络恢复或上传结果，不定时。
    private func scheduleTimer() {
        let now = clock.now()
        let next = items.filter { $0.status == .pending }.compactMap(\.nextAttemptAt).filter { $0 > now }.min()
        guard !paused, let next else {
            timer.cancel()
            return
        }
        timer.schedule(at: next) { [weak self] in
            await self?.flush()
        }
    }

    /// 在后台开始一轮上传，不等它结束。
    private func kick() {
        Task { await flush() }
    }

    /// 按记下时间插入（同一时间的排在后面）。
    private func insert(_ item: PendingCapture) {
        guard !items.contains(where: { $0.id == item.id }) else { return }
        let index = items.firstIndex { $0.capturedAt > item.capturedAt } ?? items.endIndex
        items.insert(item, at: index)
    }

    /// 更新内存里的一条并存盘（已经删掉的不写回）。
    private func update(_ item: PendingCapture) async {
        guard let index = items.firstIndex(where: { $0.id == item.id }) else { return }
        items[index] = item
        do {
            try await store.save(item)
        } catch {
            logger.error("保存待上传记录失败：\(String(describing: error), privacy: .public)")
        }
    }

    private func makeSnapshot() -> CaptureSnapshot {
        CaptureSnapshot(version: version, items: items, progress: progress, isPaused: paused)
    }

    private func emit() async {
        version += 1
        await observer?(.changed(makeSnapshot()))
    }
}
