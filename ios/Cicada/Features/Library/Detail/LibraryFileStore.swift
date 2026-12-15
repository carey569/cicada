import CicadaAdapters
import CicadaDomain
import Foundation
import UniformTypeIdentifiers
import os

/// 把记录的原文件（录音、原图、PDF 等）下载到临时目录，播放、预览、分享都用这个本机文件。
///
/// 同一个文件只下载一次（同时点两次也只请求一次）；退出登录、下次启动时清掉。
@MainActor
final class LibraryFileStore {
    static let shared = LibraryFileStore()

    /// 下载原文件的超时（秒）。文件最大 50 MB，比普通请求宽松。
    private static let timeout: TimeInterval = 120

    private let directory = URL.temporaryDirectory.appending(path: "LibraryFiles", directoryHint: .isDirectory)
    private var inFlight: [String: Task<URL, any Error>] = [:]
    private let logger = Logger(subsystem: "ai.cicada", category: "library")

    private init() {}

    /// 记录原文件在本机的地址；还没下载时先下载。
    ///
    /// - Throws: `APIError`（401 时已经通知会话）、写文件的错误、`CancellationError`。
    func localFile(recordId: String, file: RecordFile) async throws -> URL {
        let target =
            directory
            .appending(path: APIPath.segment(recordId), directoryHint: .isDirectory)
            .appending(path: Self.fileName(for: file, recordId: recordId))
        let key = target.path(percentEncoded: false)
        if FileManager.default.fileExists(atPath: key) { return target }
        if let running = inFlight[key] { return try await running.value }
        let api = AppEnvironment.shared.api
        let path = file.downloadPath
        let task = Task<URL, any Error> {
            var request = APIRequest.get(path)
            request.timeout = Self.timeout
            let (data, _) = try await api.data(for: request)
            try await Task.detached(priority: .userInitiated) {
                try FileManager.default.createDirectory(
                    at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
                try data.write(to: target, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            }.value
            return target
        }
        inFlight[key] = task
        defer { inFlight[key] = nil }
        return try await task.value
    }

    /// 清掉全部下载（退出登录、启动时）。
    func removeAll() {
        for task in inFlight.values { task.cancel() }
        inFlight = [:]
        guard FileManager.default.fileExists(atPath: directory.path(percentEncoded: false)) else { return }
        do {
            try FileManager.default.removeItem(at: directory)
        } catch {
            logger.error("清理下载的文件失败：\(String(describing: error), privacy: .public)")
        }
    }

    /// 本机文件名：上传时的文件名（去掉路径分隔符）；没有扩展名时按类型补上，QuickLook 和分享靠它认类型。
    static func fileName(for file: RecordFile, recordId: String) -> String {
        let base = (file.name ?? "").replacing("/", with: "_").replacing(":", with: "_")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let name = base.isEmpty || base.hasPrefix(".") ? "record-\(recordId)" : base
        guard (name as NSString).pathExtension.isEmpty,
            let ext = UTType(mimeType: file.mimeType)?.preferredFilenameExtension
        else { return name }
        return "\(name).\(ext)"
    }
}
