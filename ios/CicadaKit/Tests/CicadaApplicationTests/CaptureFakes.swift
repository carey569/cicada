import CicadaApplication
import CicadaDomain
import Foundation
import Synchronization

/// 服务器返回的记录（只有 ID 和原文有意义）。
func capturedRecord(id: String, text: String = "") -> RecordItem {
    RecordItem(
        id: id, kind: .text, origin: .capture, rawText: text, note: "", sourceURL: nil, file: nil, title: nil,
        summary: nil, tags: [], status: .pending, warnings: [], failure: nil, isRetryable: false, reminders: [],
        reminderSuggestions: [], capturedAt: baseTime, createdAt: nil, processedAt: nil, takenAt: nil, album: nil,
        match: nil)
}

/// 等到条件成立（最多约 2 秒）。
func eventually(_ condition: () async -> Bool) async {
    for _ in 0..<400 {
        if await condition() { return }
        try? await Task.sleep(for: .milliseconds(5))
    }
}

/// 内存里的待上传存储。
actor CaptureMemoryStore: CaptureStore {
    private(set) var rows: [String: PendingCapture] = [:]
    private var order: [String] = []

    func all() -> [PendingCapture] {
        order.compactMap { rows[$0] }.sorted { $0.capturedAt < $1.capturedAt }
    }

    func insert(_ item: PendingCapture) {
        rows[item.id] = item
        order.append(item.id)
    }

    func save(_ item: PendingCapture) {
        guard rows[item.id] != nil else { return }
        rows[item.id] = item
    }

    func delete(id: String) {
        rows[id] = nil
    }

    func contains(_ id: String) -> Bool { rows[id] != nil }
}

/// 内存里的文件目录：只记文件名和大小。
final class CaptureMemoryFiles: CaptureFileStore {
    private let files = Mutex<[String: Int64]>([:])
    private let directory = URL(filePath: "/tmp/cicada-capture-test", directoryHint: .isDirectory)
    /// 入队时文件的大小（按源文件名）。
    let sourceSizes = Mutex<[String: Int64]>([:])

    func adopt(_ source: URL, as name: String) throws -> Int64 {
        let size = sourceSizes.withLock { $0[source.lastPathComponent] } ?? 100
        files.withLock { $0[name] = size }
        return size
    }

    func url(for name: String) -> URL { directory.appending(path: name) }

    func exists(_ name: String) -> Bool { files.withLock { $0[name] != nil } }

    func remove(_ name: String) { files.withLock { _ = $0.removeValue(forKey: name) } }

    func names() -> [String] { files.withLock { Array($0.keys) } }

    func add(_ name: String) { files.withLock { $0[name] = 100 } }
}

/// 假的文字上传：默认成功；可以预设下一次的结果，或让请求一直挂着（等取消）。
actor FakeTextSender: CaptureTextSender {
    struct Call: Equatable {
        let text: String
        let key: String
        let capturedAt: Date
    }

    private(set) var calls: [Call] = []
    private var failures: [any Error] = []
    private var hold = false

    func fail(next errors: any Error...) { failures.append(contentsOf: errors) }

    func setHold(_ hold: Bool) { self.hold = hold }

    func send(text: String, capturedAt: Date, idempotencyKey: String) async throws -> RecordItem {
        calls.append(Call(text: text, key: idempotencyKey, capturedAt: capturedAt))
        let number = calls.count
        if hold {
            try await Task.sleep(for: .seconds(30))
        }
        if !failures.isEmpty {
            throw failures.removeFirst()
        }
        return capturedRecord(id: "r\(number)", text: text)
    }
}

/// 假的后台上传：记下交来的上传，结果由测试调用 `handleUploadResult` 送回。
actor FakeFileUploader: CaptureFileUploader {
    struct Start: Equatable {
        let id: String
        let token: String
        let url: URL
    }

    private(set) var started: [Start] = []
    private(set) var active: Set<String> = []
    private(set) var cancelled: [String] = []
    private(set) var cancelAllCount = 0
    private(set) var leftoversKept: Set<String>?
    private var startError: (any Error)?

    func setActive(_ ids: Set<String>) { active = ids }
    func setStartError(_ error: (any Error)?) { startError = error }
    func finish(_ id: String) { active.remove(id) }

    func startUpload(_ item: PendingCapture, fileURL: URL, token: String) throws {
        if let startError { throw startError }
        started.append(Start(id: item.id, token: token, url: fileURL))
        active.insert(item.id)
    }

    func activeUploadIDs() -> Set<String> { active }

    func removeLeftovers(keeping ids: Set<String>) { leftoversKept = ids }

    func cancel(id: String) {
        cancelled.append(id)
        active.remove(id)
    }

    func cancelAll() {
        cancelAllCount += 1
        active = []
    }
}

final class FakeConnectivity: CaptureConnectivity {
    private let online = Mutex(true)

    func set(_ value: Bool) { online.withLock { $0 = value } }

    func isOnline() -> Bool { online.withLock { $0 } }
}

/// 假定时器：记下安排的时间，测试里手动触发。
final class FakeTimer: CaptureTimer {
    private let state = Mutex<(date: Date?, fire: (@Sendable () async -> Void)?)>((nil, nil))

    var date: Date? { state.withLock { $0.date } }

    func schedule(at date: Date, _ fire: @escaping @Sendable () async -> Void) {
        state.withLock { $0 = (date, fire) }
    }

    func cancel() {
        state.withLock { $0 = (nil, nil) }
    }

    /// 触发（像到点了一样）。
    func fire() async {
        let fire = state.withLock { state in
            defer { state = (nil, nil) }
            return state.fire
        }
        await fire?()
    }
}

/// 记下队列发出的事件。
actor CaptureEventLog {
    private(set) var uploaded: [(local: String, record: String)] = []
    private(set) var snapshots: [CaptureSnapshot] = []
    /// 发出「传完了」时，存储里还有没有这一条（应当还有：先通知界面再删）。
    private(set) var storedWhenUploaded: [Bool] = []
    private let store: CaptureMemoryStore

    init(store: CaptureMemoryStore) {
        self.store = store
    }

    func record(_ event: CaptureEvent) async {
        switch event {
        case .changed(let snapshot):
            snapshots.append(snapshot)
        case .uploaded(let item, let record):
            uploaded.append((item.id, record.id))
            storedWhenUploaded.append(await store.contains(item.id))
        }
    }
}

/// 一套装好假实现的队列。
struct CaptureHarness {
    let store = CaptureMemoryStore()
    let files = CaptureMemoryFiles()
    let sender = FakeTextSender()
    let uploader = FakeFileUploader()
    let network = FakeConnectivity()
    let clock = FakeClock()
    let timer = FakeTimer()
    let log: CaptureEventLog
    let queue: CaptureQueue

    init() {
        log = CaptureEventLog(store: store)
        let counter = Mutex(0)
        queue = CaptureQueue(
            store: store,
            files: files,
            textSender: sender,
            uploader: uploader,
            connectivity: network,
            clock: clock,
            timer: timer,
            makeID: {
                counter.withLock { value in
                    value += 1
                    return "id-\(value)"
                }
            }
        )
    }

    /// 设好事件接收方。
    func observe() async {
        let log = log
        await queue.setObserver { event in await log.record(event) }
    }

    /// 某一条的当前状态。
    func item(_ id: String) async -> PendingCapture? {
        await queue.snapshot().items.first { $0.id == id }
    }

    /// 入队一个文件。
    @discardableResult
    func enqueueFile(_ name: String, mime: String = "audio/mp4", caption: String? = nil) async throws -> PendingCapture
    {
        try await queue.enqueueFile(
            NewCaptureFile(
                source: URL(filePath: "/tmp/src-\(name)"), fileName: name, mimeType: mime, caption: caption,
                takenAt: nil))
    }
}
