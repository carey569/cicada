import CicadaApplication
import Foundation
import Synchronization

/// 待上传文件的目录（`Application Support/CicadaSync/Captures/`）。
///
/// 放在 Application Support 而不是 Caches：系统清理 Caches 时，还没传的录音和照片会丢。
public struct FileCaptureStore: CaptureFileStore {
    /// 目录。
    public let directory: URL

    /// 创建（目录不存在时建好；建不起来时移入文件会报错）。
    public init(directory: URL) {
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        self.directory = directory
    }

    public func adopt(_ source: URL, as name: String) throws -> Int64 {
        let target = url(for: name)
        let manager = FileManager.default
        try? manager.removeItem(at: target)
        try manager.moveItem(at: source, to: target)
        let attributes = try manager.attributesOfItem(atPath: target.path(percentEncoded: false))
        return (attributes[.size] as? NSNumber)?.int64Value ?? 0
    }

    public func url(for name: String) -> URL {
        directory.appending(path: name, directoryHint: .notDirectory)
    }

    public func exists(_ name: String) -> Bool {
        FileManager.default.fileExists(atPath: url(for: name).path(percentEncoded: false))
    }

    public func remove(_ name: String) {
        try? FileManager.default.removeItem(at: url(for: name))
    }

    public func names() -> [String] {
        let contents =
            (try? FileManager.default.contentsOfDirectory(
                at: directory,
                includingPropertiesForKeys: [.isRegularFileKey],
                options: [.skipsHiddenFiles]
            )) ?? []
        return contents.compactMap { url in
            guard (try? url.resourceValues(forKeys: [.isRegularFileKey]))?.isRegularFile == true else { return nil }
            return url.lastPathComponent
        }
    }
}

/// 用 `Task.sleep` 实现的定时器：到点叫醒队列。App 挂起期间不会触发，回到前台时队列本来就会重传。
public final class TaskCaptureTimer: CaptureTimer {
    private let task = Mutex<Task<Void, Never>?>(nil)

    /// 创建。
    public init() {}

    public func schedule(at date: Date, _ fire: @escaping @Sendable () async -> Void) {
        let delay = max(date.timeIntervalSinceNow, 0)
        let next = Task {
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled else { return }
            await fire()
        }
        let previous = task.withLock { current in
            defer { current = next }
            return current
        }
        previous?.cancel()
    }

    public func cancel() {
        let previous = task.withLock { current in
            defer { current = nil }
            return current
        }
        previous?.cancel()
    }
}
