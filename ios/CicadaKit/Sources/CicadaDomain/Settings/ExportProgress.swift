import Foundation

/// 导出全部数据时的下载进度。
public struct ExportProgress: Sendable, Equatable {
    /// 已经收到的字节数。
    public let receivedBytes: Int64
    /// 总字节数；服务器边打包边传、没给 `Content-Length` 时为 nil。
    public let expectedBytes: Int64?

    /// 创建。`expectedBytes` 不是正数时当作不知道总大小。
    public init(receivedBytes: Int64, expectedBytes: Int64?) {
        self.receivedBytes = receivedBytes
        self.expectedBytes = expectedBytes.flatMap { $0 > 0 ? $0 : nil }
    }

    /// 完成的比例（0–1）；不知道总大小时为 nil。
    public var fraction: Double? {
        guard let expectedBytes else { return nil }
        return min(1, Double(receivedBytes) / Double(expectedBytes))
    }

    /// `已下载 1.2 MB`，知道总大小时 `已下载 1.2 MB / 20.0 MB`。
    public var text: String {
        let received = ByteCountText.format(receivedBytes)
        guard let expectedBytes else { return "已下载 \(received)" }
        return "已下载 \(received) / \(ByteCountText.format(expectedBytes))"
    }
}
