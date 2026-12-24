import CicadaApplication
import CicadaDomain
import Foundation

/// 用 HTTP + 磁盘流式 multipart 实现的文件上传（分享扩展直接上传用）。
public struct HTTPShareFileSender: ShareFileSender {
    private let client: APIClient
    private let timeZone: TimeZone
    private let temporaryDirectory: URL

    /// 创建。
    public init(
        client: APIClient,
        timeZone: TimeZone = .current,
        temporaryDirectory: URL = FileManager.default.temporaryDirectory
    ) {
        self.client = client
        self.timeZone = timeZone
        self.temporaryDirectory = temporaryDirectory
    }

    public func send(_ upload: ShareFileUpload) async throws -> RecordItem {
        guard FileManager.default.fileExists(atPath: upload.fileURL.path(percentEncoded: false)) else {
            throw CaptureLocalError.fileMissing
        }
        let body = MultipartBody()
        let bodyURL = temporaryDirectory.appending(
            path: "cicada-share-body-\(UUID().uuidString).multipart",
            directoryHint: .notDirectory
        )
        defer { try? FileManager.default.removeItem(at: bodyURL) }

        var fields: [MultipartBody.Field] = []
        if let caption = upload.caption?.trimmingCharacters(in: .whitespacesAndNewlines), !caption.isEmpty {
            fields.append(MultipartBody.Field(name: "caption", value: caption))
        }
        fields.append(
            MultipartBody.Field(name: "capturedAt", value: RFC3339.string(from: upload.capturedAt, timeZone: timeZone))
        )
        if let takenAt = upload.takenAt {
            fields.append(
                MultipartBody.Field(name: "takenAt", value: RFC3339.string(from: takenAt, timeZone: timeZone))
            )
        }

        try body.write(
            fields: fields,
            file: MultipartBody.FilePart(
                name: "file",
                fileName: upload.fileName,
                mimeType: upload.mimeType,
                url: upload.fileURL
            ),
            to: bodyURL
        )
        let request = CaptureRequests.uploadFile(
            idempotencyKey: upload.idempotencyKey,
            contentType: body.contentType
        )
        return try await client.upload(request, fromFile: bodyURL, as: RecordDTO.self).toDomain()
    }
}
