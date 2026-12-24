import CicadaDomain
import Foundation

/// 分享扩展直接上传一个文件到 `POST /api/v1/records/files` 所需的参数。
public struct ShareFileUpload: Sendable, Equatable {
    /// 待上传的本地文件地址。
    public let fileURL: URL
    /// 上传给服务器的文件名。
    public let fileName: String
    /// 文件 MIME 类型。
    public let mimeType: String
    /// 可选附言（空白视为无附言）。
    public let caption: String?
    /// 记下时间。
    public let capturedAt: Date
    /// 照片拍摄时间（只有图片需要）。
    public let takenAt: Date?
    /// 幂等键（重试同一个条目时保持不变，防止重复创建记录）。
    public let idempotencyKey: String

    /// 创建。
    public init(
        fileURL: URL,
        fileName: String,
        mimeType: String,
        caption: String? = nil,
        capturedAt: Date,
        takenAt: Date? = nil,
        idempotencyKey: String
    ) {
        self.fileURL = fileURL
        self.fileName = fileName
        self.mimeType = mimeType
        self.caption = caption
        self.capturedAt = capturedAt
        self.takenAt = takenAt
        self.idempotencyKey = idempotencyKey
    }
}

/// 分享扩展的前台流式文件上传端口（不把大文件读进内存，适配扩展约 120 MB 的内存上限）。
public protocol ShareFileSender: Sendable {
    /// 上传单个文件并返回服务器新建的记录。
    func send(_ upload: ShareFileUpload) async throws -> RecordItem
}
