import CicadaSyncAdapters
import CicadaSyncApplication
import Foundation
import Synchronization
import os

/// 用系统后台上传（background `URLSession`）实现的上传。
///
/// 只走 Wi-Fi：不用蜂窝网络、个人热点（昂贵网络）和低数据模式（受限网络）。
/// App 被挂起甚至结束后系统会继续上传，传完把 App 在后台唤起，结果从 ``UploadSessionDelegate`` 回来。
final class BackgroundUploader: Uploader {
    let delegate: UploadSessionDelegate
    private let session: URLSession

    /// 创建；同一个标识符在一个进程里只能创建一次。
    init(identifier: String) {
        let configuration = URLSessionConfiguration.background(withIdentifier: identifier)
        configuration.allowsCellularAccess = false
        configuration.allowsExpensiveNetworkAccess = false
        configuration.allowsConstrainedNetworkAccess = false
        configuration.sessionSendsLaunchEvents = true
        configuration.isDiscretionary = false
        configuration.httpShouldSetCookies = false
        configuration.httpCookieAcceptPolicy = .never
        configuration.urlCache = nil
        let queue = OperationQueue()
        queue.maxConcurrentOperationCount = 1
        queue.name = "ai.cicada.sync.upload"
        delegate = UploadSessionDelegate()
        session = URLSession(configuration: configuration, delegate: delegate, delegateQueue: queue)
    }

    func enqueue(_ job: UploadJob, credential: Credential) async throws {
        let request = UploadRequestBuilder.request(for: job, credential: credential)
        let task = session.uploadTask(with: request, fromFile: job.fileURL)
        task.taskDescription = job.key
        let attributes = try? FileManager.default.attributesOfItem(atPath: job.fileURL.path(percentEncoded: false))
        if let size = (attributes?[.size] as? NSNumber)?.int64Value {
            task.countOfBytesClientExpectsToSend = size
        }
        task.countOfBytesClientExpectsToReceive = 4 * 1024
        task.resume()
    }

    func activeKeys() async -> Set<String> {
        let tasks = await session.allTasks
        return Set(
            tasks.filter { $0.state == .running || $0.state == .suspended }.compactMap(\.taskDescription)
        )
    }

    func cancelAll() async {
        for task in await session.allTasks {
            task.cancel()
        }
    }
}

/// 后台上传的回调。结果先缓存，等 ``setResultHandler(_:)`` 设好后再交出去（被系统唤起时可能先收到结果）。
final class UploadSessionDelegate: NSObject, URLSessionDataDelegate, Sendable {
    typealias ResultHandler = @Sendable (String, UploadOutcome) async -> Void

    private struct State {
        var bodies: [Int: Data] = [:]
        var handler: ResultHandler?
        var queued: [(String, UploadOutcome)] = []
        var deliveries: [Task<Void, Never>] = []
        var onEventsFinished: (@Sendable () -> Void)?
    }

    private let state = Mutex(State())
    private let logger = Logger(subsystem: "ai.cicada.sync", category: "upload")

    /// 设置结果处理函数，并交出之前缓存的结果。
    func setResultHandler(_ handler: @escaping ResultHandler) {
        let queued = state.withLock { state in
            state.handler = handler
            defer { state.queued = [] }
            return state.queued
        }
        for (key, outcome) in queued {
            deliver(key, outcome, to: handler)
        }
    }

    /// 系统把这个会话的事件都交完后调用（App 在后台被唤起时用来通知系统可以挂起了）。
    func setEventsFinishedHandler(_ handler: @escaping @Sendable () -> Void) {
        state.withLock { $0.onEventsFinished = handler }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        state.withLock { $0.bodies[dataTask.taskIdentifier, default: Data()].append(data) }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: (any Error)?) {
        let body = state.withLock { $0.bodies.removeValue(forKey: task.taskIdentifier) } ?? Data()
        guard let key = task.taskDescription else { return }
        let status = (task.response as? HTTPURLResponse)?.statusCode
        let outcome = UploadResponseClassifier.classify(statusCode: status, body: body, error: error)
        let handler = state.withLock { state -> ResultHandler? in
            if state.handler == nil { state.queued.append((key, outcome)) }
            return state.handler
        }
        if let handler {
            deliver(key, outcome, to: handler)
        }
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        let (deliveries, finished) = state.withLock { state in
            defer { state.deliveries = [] }
            return (state.deliveries, state.onEventsFinished)
        }
        // 等结果都写进同步队列再通知系统，否则 App 可能在写完之前就被挂起。
        Task {
            for delivery in deliveries {
                await delivery.value
            }
            finished?()
        }
    }

    private func deliver(_ key: String, _ outcome: UploadOutcome, to handler: @escaping ResultHandler) {
        logger.info("上传结果 \(key, privacy: .public)：\(String(describing: outcome), privacy: .public)")
        let delivery = Task { await handler(key, outcome) }
        state.withLock { state in
            state.deliveries.removeAll { $0.isCancelled }
            state.deliveries.append(delivery)
            if state.deliveries.count > 200 { state.deliveries.removeFirst(state.deliveries.count - 200) }
        }
    }
}
