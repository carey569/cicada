import CicadaApplication
import CicadaDomain
import Foundation
import Synchronization
import os

/// 用 HTTP 实现的数据导出（`POST /api/v1/exports`）：zip 边收边写进文件，报告进度，可以取消。
///
/// 服务器先把全部数据打包好再开始传（数据多时要等一会儿，这期间一个字节都不发），之后流式传输、不给总大小。
/// 所以两次收到数据之间最多等 10 分钟、不设总超时（网页版是总共 10 分钟）。
/// 请求头和 401 的处理和普通请求一样（用 `APIClient` 生成请求、解析错误）。
public struct HTTPDataExporter: DataExporter {
    /// 两次收到数据之间最多等多久（秒）。
    public static let idleTimeout: TimeInterval = 600

    /// 服务器没给文件名时用的。
    static let fallbackFileName = "cicada-export.zip"

    private let client: APIClient

    /// 创建。用 `client` 的会话配置（测试里是假服务器）另开一个会话，换成导出的超时。
    public init(client: APIClient) {
        self.client = client
    }

    public func export(
        password: String,
        into directory: URL,
        progress: @escaping @Sendable (ExportProgress) -> Void
    ) async throws -> ExportedArchive {
        var request = try APIRequest.post("/api/v1/exports", json: ExportBody(password: password))
        request.timeout = Self.idleTimeout
        let (urlRequest, credential) = try await client.urlRequest(for: request)
        let fileManager = FileManager.default
        do {
            try fileManager.createDirectory(at: directory, withIntermediateDirectories: true)
        } catch {
            throw DataExportError.storageFailed
        }
        let partial = directory.appending(path: "export-\(UUID().uuidString).part")

        let configuration = client.session.configuration
        configuration.timeoutIntervalForRequest = Self.idleTimeout
        let transfer = ExportTransfer(destination: partial, progress: progress)
        let session = URLSession(configuration: configuration, delegate: transfer, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }

        let outcome: ExportTransfer.Outcome
        do {
            outcome = try await transfer.run(urlRequest, in: session)
        } catch let error as DataExportError {
            try? fileManager.removeItem(at: partial)
            throw error
        } catch {
            try? fileManager.removeItem(at: partial)
            throw Task.isCancelled ? CancellationError() : APIClient.transportError(error)
        }

        guard (200..<300).contains(outcome.response.statusCode) else {
            try? fileManager.removeItem(at: partial)
            // 出错时是统一响应体：解析成 APIError 抛出（401 时通知会话）。
            _ = try client.decode(
                ErrorPayload.self, data: outcome.errorBody, response: outcome.response, sentWith: credential)
            throw APIError.invalidResponse(status: outcome.response.statusCode)
        }

        let name = Self.fileName(contentDisposition: outcome.response.value(forHTTPHeaderField: "Content-Disposition"))
        let target = directory.appending(path: name)
        do {
            if fileManager.fileExists(atPath: target.path()) {
                try fileManager.removeItem(at: target)
            }
            try fileManager.moveItem(at: partial, to: target)
        } catch {
            try? fileManager.removeItem(at: partial)
            throw DataExportError.storageFailed
        }
        return ExportedArchive(url: target, byteCount: outcome.receivedBytes)
    }

    /// 从 `Content-Disposition` 取文件名（优先 RFC 6266 的 `filename*=UTF-8''…`），只保留最后一段，去掉开头的点；
    /// 取不到时用 `cicada-export.zip`。
    static func fileName(contentDisposition header: String?) -> String {
        guard let header else { return fallbackFileName }
        var candidate: String?
        if let range = header.range(of: "filename*=UTF-8''", options: .caseInsensitive) {
            let value = header[range.upperBound...].prefix { $0 != ";" }
            candidate = String(value).trimmingCharacters(in: .whitespaces).removingPercentEncoding
        }
        if candidate == nil, let range = header.range(of: "filename=", options: .caseInsensitive) {
            let value = header[range.upperBound...].prefix { $0 != ";" }
            candidate = String(value).trimmingCharacters(in: CharacterSet.whitespaces.union(["\""]))
        }
        let lastComponent = candidate?.split(whereSeparator: { $0 == "/" || $0 == "\\" }).last.map(String.init)
        let cleaned = lastComponent.map { String($0.drop(while: { $0 == "." })) }?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard let cleaned, !cleaned.isEmpty else { return fallbackFileName }
        return cleaned
    }
}

/// 导出的请求体（`ExportRequest`）。
private struct ExportBody: Encodable {
    let password: String
}

/// 错误响应的 `data`（只为了借用 `APIClient.decode` 抛出错误，不会真的解析出来）。
private struct ErrorPayload: Decodable {}

/// 一次导出的传输：会话的代理，把收到的数据写进文件。状态都在锁里，代理在会话自己的队列上调用。
private final class ExportTransfer: NSObject, URLSessionDataDelegate {
    /// 传完时的结果。
    struct Outcome: Sendable {
        /// 响应头。
        let response: HTTPURLResponse
        /// 写进文件的字节数（成功时）。
        let receivedBytes: Int64
        /// 出错时的响应体（统一响应体）。
        let errorBody: Data
    }

    private struct State {
        var continuation: CheckedContinuation<Outcome, any Error>?
        var response: HTTPURLResponse?
        var file: FileHandle?
        var receivedBytes: Int64 = 0
        var reportedBytes: Int64 = 0
        var errorBody = Data()
        var failure: DataExportError?
    }

    /// 每收到这么多字节报告一次进度。
    private static let reportInterval: Int64 = 256 * 1024
    /// 错误响应体最多留这么多。
    private static let errorBodyLimit = 64 * 1024

    private let destination: URL
    private let progress: @Sendable (ExportProgress) -> Void
    private let state = Mutex(State())
    private let logger = Logger(subsystem: "ai.cicada", category: "export")

    init(destination: URL, progress: @escaping @Sendable (ExportProgress) -> Void) {
        self.destination = destination
        self.progress = progress
    }

    /// 发请求，等传完。任务被取消时取消请求（抛出 `URLError.cancelled`）。
    func run(_ request: URLRequest, in session: URLSession) async throws -> Outcome {
        let task = session.dataTask(with: request)
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                state.withLock { $0.continuation = continuation }
                task.resume()
            }
        } onCancel: {
            task.cancel()
        }
    }

    func urlSession(
        _ session: URLSession,
        dataTask: URLSessionDataTask,
        didReceive response: URLResponse,
        completionHandler: @escaping @Sendable (URLSession.ResponseDisposition) -> Void
    ) {
        guard let http = response as? HTTPURLResponse else {
            completionHandler(.cancel)
            return
        }
        guard (200..<300).contains(http.statusCode) else {
            state.withLock { $0.response = http }
            completionHandler(.allow)
            return
        }
        let file: FileHandle
        do {
            guard FileManager.default.createFile(atPath: destination.path(), contents: nil) else {
                throw CocoaError(.fileWriteUnknown)
            }
            file = try FileHandle(forWritingTo: destination)
        } catch {
            logger.error("建不了导出文件：\(String(describing: error), privacy: .public)")
            state.withLock { $0.failure = .storageFailed }
            completionHandler(.cancel)
            return
        }
        state.withLock {
            $0.response = http
            $0.file = file
        }
        progress(ExportProgress(receivedBytes: 0, expectedBytes: http.expectedContentLength))
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        var writeFailed = false
        let report: ExportProgress? = state.withLock { state in
            guard let response = state.response else { return nil }
            guard let file = state.file else {
                if state.errorBody.count < Self.errorBodyLimit { state.errorBody.append(data) }
                return nil
            }
            do {
                try file.write(contentsOf: data)
            } catch {
                state.failure = .storageFailed
                writeFailed = true
                return nil
            }
            state.receivedBytes += Int64(data.count)
            guard state.receivedBytes - state.reportedBytes >= Self.reportInterval else { return nil }
            state.reportedBytes = state.receivedBytes
            return ExportProgress(receivedBytes: state.receivedBytes, expectedBytes: response.expectedContentLength)
        }
        if writeFailed {
            logger.error("写导出文件失败，取消下载")
            dataTask.cancel()
        }
        if let report { progress(report) }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: (any Error)?) {
        let (continuation, result) = state.withLock {
            state -> (CheckedContinuation<Outcome, any Error>?, Result<Outcome, any Error>) in
            if let file = state.file {
                do {
                    try file.close()
                } catch {
                    state.failure = state.failure ?? .storageFailed
                }
            }
            state.file = nil
            let continuation = state.continuation
            state.continuation = nil
            if let failure = state.failure { return (continuation, .failure(failure)) }
            if let error { return (continuation, .failure(error)) }
            guard let response = state.response else { return (continuation, .failure(URLError(.badServerResponse))) }
            let outcome = Outcome(response: response, receivedBytes: state.receivedBytes, errorBody: state.errorBody)
            return (continuation, .success(outcome))
        }
        if case .success(let outcome) = result, (200..<300).contains(outcome.response.statusCode) {
            progress(ExportProgress(receivedBytes: outcome.receivedBytes, expectedBytes: outcome.receivedBytes))
        }
        continuation?.resume(with: result)
    }
}
