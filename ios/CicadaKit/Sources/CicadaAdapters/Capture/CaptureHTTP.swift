import CicadaApplication
import CicadaDomain
import Foundation

/// 「记」用到的接口请求（和网页版 `features/capture/api.ts` 一致）。
public enum CaptureRequests {
    /// 新建文字或链接记录。
    public static let recordsPath = "/api/v1/records"
    /// 上传文件。
    public static let filesPath = "/api/v1/records/files"
    /// 后台上传的超时：两次收发数据之间最长等多久（秒）。整个上传不设总时长。
    public static let uploadIdleTimeout: TimeInterval = 120

    private struct CreateRecordBody: Encodable {
        let text: String
        let capturedAt: Date
    }

    /// `POST /records`：`{text, capturedAt}`，带幂等键。
    public static func createText(text: String, capturedAt: Date, idempotencyKey: String) throws -> APIRequest {
        try APIRequest.post(recordsPath, json: CreateRecordBody(text: text, capturedAt: capturedAt))
            .idempotencyKey(idempotencyKey)
    }

    /// `POST /records/files` 的请求（请求体另外写成文件），带幂等键。
    public static func uploadFile(idempotencyKey: String, contentType: String) -> APIRequest {
        APIRequest(
            method: .post,
            path: filesPath,
            contentType: contentType,
            idempotencyKey: idempotencyKey,
            timeout: uploadIdleTimeout
        )
    }

    /// 文件上传的字段：`caption`（有附言时）、`capturedAt`、`takenAt`（有拍摄时间时），时间是 RFC 3339。
    ///
    /// - Parameter timeZone: 时间按哪个时区写偏移（不影响表示的时刻）。
    public static func uploadFields(for item: PendingCapture, timeZone: TimeZone = .current) -> [MultipartBody.Field] {
        guard case .file(let file, let caption) = item.content else { return [] }
        var fields: [MultipartBody.Field] = []
        if let caption, !caption.isEmpty {
            fields.append(MultipartBody.Field(name: "caption", value: caption))
        }
        fields.append(
            MultipartBody.Field(name: "capturedAt", value: RFC3339.string(from: item.capturedAt, timeZone: timeZone)))
        if let takenAt = file.takenAt {
            fields.append(
                MultipartBody.Field(name: "takenAt", value: RFC3339.string(from: takenAt, timeZone: timeZone)))
        }
        return fields
    }

    /// 把一条待上传文件的请求体写到 `destination`，返回请求。
    ///
    /// - Throws: 不是文件记录（`CaptureLocalError.fileMissing`）、读写文件出错。
    public static func writeUpload(
        for item: PendingCapture,
        fileURL: URL,
        to destination: URL,
        body: MultipartBody = MultipartBody()
    ) throws -> APIRequest {
        guard let file = item.file else { throw CaptureLocalError.fileMissing }
        try body.write(
            fields: uploadFields(for: item),
            file: MultipartBody.FilePart(
                name: "file", fileName: file.uploadName, mimeType: file.mimeType, url: fileURL),
            to: destination
        )
        return uploadFile(idempotencyKey: item.idempotencyKey, contentType: body.contentType)
    }
}

/// 用 HTTP 实现的文字记录上传。
public struct HTTPCaptureTextSender: CaptureTextSender {
    private let client: APIClient

    /// 创建。
    public init(client: APIClient) {
        self.client = client
    }

    public func send(text: String, capturedAt: Date, idempotencyKey: String) async throws -> RecordItem {
        let request = try CaptureRequests.createText(text: text, capturedAt: capturedAt, idempotencyKey: idempotencyKey)
        return try await client.send(request, as: RecordDTO.self).toDomain()
    }
}

/// 用 HTTP 实现的撤销识别出的提醒。
public struct HTTPReminderUndoGateway: ReminderUndoGateway {
    private let client: APIClient

    /// 创建。
    public init(client: APIClient) {
        self.client = client
    }

    public func undo(reminderId: String) async throws {
        var query = APIQuery()
        // undo：撤销自动识别出的提醒（服务器把它当作识别不准的反馈）。
        query.add("reason", "undo")
        let request = APIRequest(
            method: .delete,
            path: "/api/v1/reminders/\(APIPath.segment(reminderId))",
            query: query
        )
        try await client.send(request)
    }
}
