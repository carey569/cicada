import CicadaSyncApplication
import CryptoKit
import Foundation

/// key = `localIdentifier` 的 UTF-8 字节做 sha256，取十六进制前 32 个字符（小写）。
///
/// 标识符里有 `/`，也不想把手机内部的标识直接写进 URL。
public struct SHA256AssetKeying: AssetKeying {
    /// 创建。
    public init() {}

    public func key(for localIdentifier: String) -> String {
        let digest = SHA256.hash(data: Data(localIdentifier.utf8))
        return digest.map { String(format: "%02x", $0) }.joined().prefix(32).lowercased()
    }
}

/// 系统时钟。
public struct SystemClock: SyncClock {
    /// 创建。
    public init() {}

    public func now() -> Date { Date() }
}

/// 存放已导出原图的目录。
///
/// 放在 Application Support 下而不是 Caches：系统清理 Caches 时，正在后台上传的文件会消失。
/// 目录不参与 iCloud 备份。
public struct FileCacheDirectory: CacheDirectory {
    public let url: URL

    /// 创建目录（已存在时不报错），并标记为不备份。
    public init(url: URL) throws {
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        var marked = url
        try marked.setResourceValues(values)
        self.url = url
    }

    public func fileURL(named name: String) -> URL {
        url.appending(path: name, directoryHint: .notDirectory)
    }

    public func remove(named name: String) {
        try? FileManager.default.removeItem(at: fileURL(named: name))
    }

    public func exists(named name: String) -> Bool {
        FileManager.default.fileExists(atPath: fileURL(named: name).path(percentEncoded: false))
    }

    public func fileNames() -> [String] {
        (try? FileManager.default.contentsOfDirectory(atPath: url.path(percentEncoded: false))) ?? []
    }
}
