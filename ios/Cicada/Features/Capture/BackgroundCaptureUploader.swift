import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Network
import Synchronization
import os

/// 「记」的文件上传：系统后台上传（background `URLSession`），App 切到后台、被挂起也能传完。
///
/// 和相册同步不同，用户主动记录的内容允许走蜂窝网络、个人热点和低数据模式。
/// 先把 multipart 请求体写成 `Captures/Uploads/<ID>_<标记>.body`，再交给系统；传完（含失败、取消）删掉。
/// 结果从 ``CaptureUploadDelegate`` 回到 `CaptureQueue`。
final class BackgroundCaptureUploader: CaptureFileUploader {
    /// 会话标识符：`<bundle id>.capture-upload`。
    let identifier: String
    /// 会话代理（结果、进度、后台唤起）。
    let delegate: CaptureUploadDelegate
    private let session: URLSession
    private let client: APIClient
    private let bodyDirectory: URL

    /// 创建；同一个标识符在一个进程里只能创建一次。
    init(identifier: String, client: APIClient, credentials: any CredentialProvider, bodyDirectory: URL) {
        self.identifier = identifier
        self.client = client
        self.bodyDirectory = bodyDirectory
        try? FileManager.default.createDirectory(at: bodyDirectory, withIntermediateDirectories: true)
        let configuration = URLSessionConfiguration.background(withIdentifier: identifier)
        configuration.allowsCellularAccess = true
        configuration.allowsExpensiveNetworkAccess = true
        configuration.allowsConstrainedNetworkAccess = true
        configuration.sessionSendsLaunchEvents = true
        configuration.isDiscretionary = false
        configuration.httpShouldSetCookies = false
        configuration.httpCookieAcceptPolicy = .never
        configuration.urlCache = nil
        let queue = OperationQueue()
        queue.maxConcurrentOperationCount = 1
        queue.name = "ai.cicada.capture-upload"
        delegate = CaptureUploadDelegate(client: client, credentials: credentials, bodyDirectory: bodyDirectory)
        session = URLSession(configuration: configuration, delegate: delegate, delegateQueue: queue)
    }

    func startUpload(_ item: PendingCapture, fileURL: URL, token: String) async throws {
        let body = MultipartBody()
        // 先生成请求（没登录时在这里失败），再写请求体。
        let (request, _) = try await client.urlRequest(
            for: CaptureRequests.uploadFile(idempotencyKey: item.idempotencyKey, contentType: body.contentType))
        let bodyURL = CaptureUploadDelegate.bodyURL(in: bodyDirectory, id: item.id, token: token)
        do {
            _ = try CaptureRequests.writeUpload(for: item, fileURL: fileURL, to: bodyURL, body: body)
        } catch {
            try? FileManager.default.removeItem(at: bodyURL)
            throw error
        }
        let task = session.uploadTask(with: request, fromFile: bodyURL)
        task.taskDescription = CaptureUploadDelegate.describe(id: item.id, token: token)
        let attributes = try? FileManager.default.attributesOfItem(atPath: bodyURL.path(percentEncoded: false))
        if let size = (attributes?[.size] as? NSNumber)?.int64Value {
            task.countOfBytesClientExpectsToSend = size
        }
        task.countOfBytesClientExpectsToReceive = 16 * 1024
        task.resume()
    }

    func activeUploadIDs() async -> Set<String> {
        let tasks = await session.allTasks
        return Set(
            tasks.filter { $0.state == .running || $0.state == .suspended }
                .compactMap { CaptureUploadDelegate.parse($0.taskDescription)?.id }
        )
    }

    func removeLeftovers(keeping ids: Set<String>) async {
        let names =
            (try? FileManager.default.contentsOfDirectory(atPath: bodyDirectory.path(percentEncoded: false))) ?? []
        for name in names {
            let id = name.split(separator: "_", maxSplits: 1).first.map(String.init) ?? name
            guard !ids.contains(id) else { continue }
            try? FileManager.default.removeItem(at: bodyDirectory.appending(path: name))
        }
    }

    func cancel(id: String) async {
        for task in await session.allTasks where CaptureUploadDelegate.parse(task.taskDescription)?.id == id {
            task.cancel()
        }
    }

    func cancelAll() async {
        for task in await session.allTasks {
            task.cancel()
        }
    }
}

/// 后台上传的回调。结果先缓存，等 ``setResultHandler(_:)`` 设好后再交出去（被系统唤起时可能先收到结果）。
final class CaptureUploadDelegate: NSObject, URLSessionDataDelegate, Sendable {
    typealias ResultHandler = @Sendable (_ id: String, _ token: String, _ result: CaptureUploadResult) async -> Void
    typealias ProgressHandler = @Sendable (_ id: String, _ token: String, _ fraction: Double) async -> Void

    private struct State {
        var bodies: [Int: Data] = [:]
        var percents: [Int: Int] = [:]
        var resultHandler: ResultHandler?
        var progressHandler: ProgressHandler?
        var queued: [(id: String, token: String, result: CaptureUploadResult)] = []
        var deliveries: [Task<Void, Never>] = []
        var onEventsFinished: (@Sendable () -> Void)?
    }

    private let state = Mutex(State())
    private let client: APIClient
    private let credentials: any CredentialProvider
    private let bodyDirectory: URL
    private let logger = Logger(subsystem: "ai.cicada", category: "capture-upload")

    init(client: APIClient, credentials: any CredentialProvider, bodyDirectory: URL) {
        self.client = client
        self.credentials = credentials
        self.bodyDirectory = bodyDirectory
    }

    /// 任务描述：`<记录 ID>|<上传标记>`。
    static func describe(id: String, token: String) -> String { "\(id)|\(token)" }

    /// 从任务描述读出记录 ID 和上传标记。
    static func parse(_ description: String?) -> (id: String, token: String)? {
        guard let parts = description?.split(separator: "|", maxSplits: 1), parts.count == 2 else { return nil }
        return (String(parts[0]), String(parts[1]))
    }

    /// 请求体文件：`<目录>/<ID>_<标记>.body`（同一条重新上传时不会删掉别人的）。
    static func bodyURL(in directory: URL, id: String, token: String) -> URL {
        directory.appending(path: "\(id)_\(token).body", directoryHint: .notDirectory)
    }

    /// 设置结果处理函数，并交出之前缓存的结果。
    func setResultHandler(_ handler: @escaping ResultHandler) {
        let queued = state.withLock { state in
            state.resultHandler = handler
            defer { state.queued = [] }
            return state.queued
        }
        for entry in queued {
            track(Task { await handler(entry.id, entry.token, entry.result) })
        }
    }

    /// 设置进度处理函数。
    func setProgressHandler(_ handler: @escaping ProgressHandler) {
        state.withLock { $0.progressHandler = handler }
    }

    /// 系统把这个会话的事件都交完后调用（App 在后台被唤起时用来通知系统可以挂起了）。
    func setEventsFinishedHandler(_ handler: @escaping @Sendable () -> Void) {
        state.withLock { $0.onEventsFinished = handler }
    }

    // MARK: - URLSessionDataDelegate

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        state.withLock { $0.bodies[dataTask.taskIdentifier, default: Data()].append(data) }
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        didSendBodyData bytesSent: Int64,
        totalBytesSent: Int64,
        totalBytesExpectedToSend: Int64
    ) {
        guard totalBytesExpectedToSend > 0, let (id, token) = Self.parse(task.taskDescription) else { return }
        let percent = Int(min(totalBytesSent * 100 / totalBytesExpectedToSend, 100))
        let handler = state.withLock { state -> ProgressHandler? in
            // 每变化 1% 才报一次，免得界面刷新太频繁。
            guard state.percents[task.taskIdentifier] != percent else { return nil }
            state.percents[task.taskIdentifier] = percent
            return state.progressHandler
        }
        guard let handler else { return }
        Task { await handler(id, token, Double(percent) / 100) }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: (any Error)?) {
        let body =
            state.withLock { state in
                state.percents[task.taskIdentifier] = nil
                return state.bodies.removeValue(forKey: task.taskIdentifier)
            } ?? Data()
        guard let (id, token) = Self.parse(task.taskDescription) else { return }
        try? FileManager.default.removeItem(at: Self.bodyURL(in: bodyDirectory, id: id, token: token))
        let response = task.response as? HTTPURLResponse
        let sentToken = Self.bearerToken(of: task.originalRequest)
        let errorDescription = error.map { String(describing: $0) }
        logger.info(
            "上传 \(id, privacy: .public) 结束：HTTP \(response?.statusCode ?? 0)，\(errorDescription ?? "无错误", privacy: .public)"
        )
        let delivery = Task {
            let result = await self.result(body: body, response: response, error: error, sentToken: sentToken)
            await self.deliver(id: id, token: token, result: result)
        }
        track(delivery)
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        let (deliveries, finished) = state.withLock { state in
            defer { state.deliveries = [] }
            return (state.deliveries, state.onEventsFinished)
        }
        // 等结果都交给队列（并开始下一条）再通知系统，否则 App 可能在写完之前就被挂起。
        Task {
            for delivery in deliveries {
                await delivery.value
            }
            finished?()
        }
    }

    // MARK: - 内部

    /// 响应 → 结果。401 时（发请求用的令牌还是当前令牌）由 HTTP 客户端通知会话回到登录页。
    private func result(body: Data, response: HTTPURLResponse?, error: (any Error)?, sentToken: String?) async
        -> CaptureUploadResult
    {
        if let error {
            return .failed(APIClient.transportError(error))
        }
        guard let response else {
            return .failed(APIError(code: APIErrorCode.networkError, message: "没有收到服务器响应", httpStatus: 0))
        }
        let current = (try? await credentials.load()) ?? nil
        let credential = current?.token == sentToken ? current : nil
        do {
            let record = try client.decode(RecordDTO.self, data: body, response: response, sentWith: credential)
            return .created(record.toDomain())
        } catch {
            return .failed(error)
        }
    }

    private func deliver(id: String, token: String, result: CaptureUploadResult) async {
        let handler = state.withLock { state -> ResultHandler? in
            if state.resultHandler == nil { state.queued.append((id, token, result)) }
            return state.resultHandler
        }
        await handler?(id, token, result)
    }

    private func track(_ delivery: Task<Void, Never>) {
        state.withLock { state in
            state.deliveries.removeAll { $0.isCancelled }
            state.deliveries.append(delivery)
            if state.deliveries.count > 100 { state.deliveries.removeFirst(state.deliveries.count - 100) }
        }
    }

    private static func bearerToken(of request: URLRequest?) -> String? {
        guard let value = request?.value(forHTTPHeaderField: APIHeader.authorization), value.hasPrefix("Bearer ")
        else { return nil }
        return String(value.dropFirst("Bearer ".count))
    }
}

/// 用 `NWPathMonitor` 判断有没有网络（任何网络都算：用户主动记录的内容允许走蜂窝）。
final class CaptureConnectivityMonitor: CaptureConnectivity, Sendable {
    private let monitor = NWPathMonitor()
    /// 网络变化：有网为 true（只能有一个消费者）。
    let changes: AsyncStream<Bool>

    init() {
        let (stream, continuation) = AsyncStream.makeStream(of: Bool.self, bufferingPolicy: .bufferingNewest(1))
        changes = stream
        monitor.pathUpdateHandler = { path in
            continuation.yield(path.status == .satisfied)
        }
        monitor.start(queue: DispatchQueue(label: "ai.cicada.capture-network"))
    }

    func isOnline() -> Bool {
        monitor.currentPath.status == .satisfied
    }
}
