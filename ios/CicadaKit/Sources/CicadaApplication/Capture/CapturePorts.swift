import CicadaDomain
import Foundation

/// 待上传队列的本机存储（SQLite）。
public protocol CaptureStore: Sendable {
    /// 全部待上传记录，按记下时间从早到晚。
    func all() async throws -> [PendingCapture]

    /// 写入新的一条。
    func insert(_ item: PendingCapture) async throws

    /// 保存已有的一条（按 ID 更新；不存在的忽略，免得把刚删掉的写回来）。
    func save(_ item: PendingCapture) async throws

    /// 删除。
    func delete(id: String) async throws
}

/// 待上传文件所在的目录（`Application Support/CicadaSync/Captures/`）。
public protocol CaptureFileStore: Sendable {
    /// 把一个临时文件移进目录，改名为 `name`；返回字节数。
    func adopt(_ source: URL, as name: String) throws -> Int64

    /// 目录里某个文件的地址。
    func url(for name: String) -> URL

    /// 文件在不在。
    func exists(_ name: String) -> Bool

    /// 删除一个文件（不存在也不报错）。
    func remove(_ name: String)

    /// 目录里全部文件名（不含子目录）。
    func names() -> [String]
}

/// 文字记录的上传（`POST /records`，走普通请求）。
public protocol CaptureTextSender: Sendable {
    /// 新建文字或链接记录。
    ///
    /// - Throws: `APIError`（含网络错误、超时）、`CancellationError`。
    func send(text: String, capturedAt: Date, idempotencyKey: String) async throws -> RecordItem
}

/// 文件的上传（`POST /records/files`，走系统后台上传，App 切到后台也能传完）。
///
/// 结果和进度通过 ``CaptureQueue/handleUploadResult(id:token:result:)``、
/// ``CaptureQueue/handleProgress(id:token:fraction:)`` 回来，`token` 原样带回。
public protocol CaptureFileUploader: Sendable {
    /// 生成 multipart 请求体，交给系统上传。
    ///
    /// - Parameters:
    ///   - item: 待上传的记录（幂等键、记下时间）。
    ///   - fileURL: 文件在本机的地址。
    ///   - token: 这一次上传的标记（``PendingCapture/uploadToken``）。
    /// - Throws: 没登录（`APIError.notSignedIn`）、写请求体失败等；抛出时没有交给系统。
    func startUpload(_ item: PendingCapture, fileURL: URL, token: String) async throws

    /// 系统里还在排队或上传中的记录 ID。
    func activeUploadIDs() async -> Set<String>

    /// 删掉不在 `ids` 里的上传留下的临时文件（启动时调用）。
    func removeLeftovers(keeping ids: Set<String>) async

    /// 取消一条的上传（结果会以 `CancellationError` 回来）。
    func cancel(id: String) async

    /// 取消全部上传。
    func cancelAll() async
}

/// 网络是否可用（没网时不开始上传，等网络恢复再传）。
public protocol CaptureConnectivity: Sendable {
    /// 现在有没有网络。
    func isOnline() async -> Bool
}

/// 退避到时后叫醒队列。
public protocol CaptureTimer: Sendable {
    /// 在 `date` 调用 `fire`（替换之前的安排）。
    func schedule(at date: Date, _ fire: @escaping @Sendable () async -> Void)

    /// 取消安排。
    func cancel()
}

/// 撤销加工时自动识别出的提醒（`DELETE /reminders/{id}?reason=undo`）。
public protocol ReminderUndoGateway: Sendable {
    /// 撤销（服务器上是取消，保留历史）。
    ///
    /// - Throws: `APIError`，如 `REMINDER_NOT_FOUND`。
    func undo(reminderId: String) async throws
}

/// 本机出错。
public enum CaptureLocalError: Error, Equatable {
    /// 本机的文件不见了。
    case fileMissing
    /// 内容是空的。
    case empty
    /// 文件超过 50 MB。
    case fileTooLarge
}

/// 一次上传的结果。
public enum CaptureUploadResult: Sendable {
    /// 服务器建好了记录（新建或按幂等键重放）。
    case created(RecordItem)
    /// 失败：`APIError`、`CancellationError` 或其它本机错误。
    case failed(any Error)
}

/// 待上传队列的当前状态（界面用）。
public struct CaptureSnapshot: Sendable, Equatable {
    /// 每次变化加一（界面据此丢掉过期的快照）。
    public let version: Int
    /// 待上传的记录，按记下时间从早到晚。
    public let items: [PendingCapture]
    /// 记录 ID → 上传进度（0–1），只有上传中的有。
    public let progress: [String: Double]
    /// 暂停了（没登录或 401）。
    public let isPaused: Bool

    /// 创建。
    public init(version: Int, items: [PendingCapture], progress: [String: Double], isPaused: Bool) {
        self.version = version
        self.items = items
        self.progress = progress
        self.isPaused = isPaused
    }

    /// 空的。
    public static let empty = CaptureSnapshot(version: 0, items: [], progress: [:], isPaused: true)
}

/// 队列发出的事件。
public enum CaptureEvent: Sendable {
    /// 状态变了。
    case changed(CaptureSnapshot)
    /// 一条传完了（在从队列删掉之前发出，界面可以先把服务器上的记录放进时间线，避免闪一下）。
    case uploaded(PendingCapture, RecordItem)
}

/// 新录入的文件。
public struct NewCaptureFile: Sendable {
    /// 临时文件（入队时移进队列的目录）。
    public let source: URL
    /// 上传用的文件名。
    public let fileName: String
    /// 类型。
    public let mimeType: String
    /// 附言。
    public let caption: String?
    /// 照片的拍摄时间。
    public let takenAt: Date?

    /// 创建。
    public init(source: URL, fileName: String, mimeType: String, caption: String?, takenAt: Date?) {
        self.source = source
        self.fileName = fileName
        self.mimeType = mimeType
        self.caption = caption
        self.takenAt = takenAt
    }
}
