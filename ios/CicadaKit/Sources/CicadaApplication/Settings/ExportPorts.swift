import CicadaDomain
import Foundation

/// 导出全部数据（`POST /exports`）：再校验一次密码，把 zip 下载到本机文件。
public protocol DataExporter: Sendable {
    /// 导出到 `directory` 下的一个文件（文件名用服务器给的），返回它。
    ///
    /// - Parameters:
    ///   - password: 登录密码（导出包含全部个人数据，要再确认一次）。
    ///   - directory: 放导出文件的目录，没有时会创建。
    ///   - progress: 下载进度（在任意线程调用）。
    /// - Throws: ``APIError``（密码不正确是 `LOGIN_FAILED`）、``DataExportError``、任务被取消时 `CancellationError`。
    func export(
        password: String,
        into directory: URL,
        progress: @escaping @Sendable (ExportProgress) -> Void
    ) async throws -> ExportedArchive
}

/// 下载好的导出文件。
public struct ExportedArchive: Sendable, Equatable {
    /// 本机文件地址。
    public let url: URL
    /// 大小（字节）。
    public let byteCount: Int64

    /// 创建。
    public init(url: URL, byteCount: Int64) {
        self.url = url
        self.byteCount = byteCount
    }

    /// 文件名，如 `cicada-export-20261215-103000.zip`。
    public var fileName: String { url.lastPathComponent }
}

/// 导出时本机出的错（接口的错误是 ``APIError``）。
public enum DataExportError: Error, Sendable, Equatable {
    /// 写不进本机文件（多半是存储空间不够）。
    case storageFailed
}
