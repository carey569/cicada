import Foundation

/// 待上传记录的状态。
///
/// ```
/// pending ──上传──▶ uploading ──成功──▶ done（随即从队列删除）
///    ▲                  │
///    ├──网络错误、5xx（退避）┤
///    ├──被打断、401（不计次数）┘
///    │                  └──不可重试的错误──▶ failed
///    └──────────用户点「重试」─────────────────┘
/// ```
public enum CaptureStatus: String, Sendable, CaseIterable {
    /// 等待上传（含退避中、等登录）。
    case pending
    /// 上传中（文字请求在路上，或文件已经交给系统后台上传）。
    case uploading
    /// 上传失败，不会自动重试（用户可以重试或删除）。
    case failed
    /// 已经上传，服务器建好了记录。
    case done
}

/// 待上传的文件（录音、照片、其它文件）。
public struct CaptureFile: Sendable, Equatable {
    /// 存在本机「Captures」目录里的文件名（`<本地 ID>.<扩展名>`）。
    public let storedName: String
    /// 上传时用的文件名，如 `录音-20261215-142233.m4a`、`IMG_0001.HEIC`。
    public let uploadName: String
    /// 类型，如 `audio/mp4`、`image/jpeg`。
    public let mimeType: String
    /// 字节数。
    public let byteCount: Int64
    /// 照片的拍摄时间（从 EXIF 读出；不是照片或读不出时为 nil）。
    public let takenAt: Date?

    /// 创建。
    public init(storedName: String, uploadName: String, mimeType: String, byteCount: Int64, takenAt: Date?) {
        self.storedName = storedName
        self.uploadName = uploadName
        self.mimeType = mimeType
        self.byteCount = byteCount
        self.takenAt = takenAt
    }
}

/// 待上传的内容。
public enum CaptureContent: Sendable, Equatable {
    /// 文字或链接（`POST /records`）。
    case text(String)
    /// 文件和可选的附言（`POST /records/files`）。
    case file(CaptureFile, caption: String?)
}

/// 状态流转不合法（比如对上传中的记录点「重试」）。
public struct CaptureTransitionError: Error, Equatable, CustomStringConvertible {
    /// 当时的状态。
    public let status: CaptureStatus
    /// 想做的操作。
    public let action: String

    public var description: String { "待上传记录在 \(status.rawValue) 状态下不能\(action)" }
}

/// 待上传队列里的错误码（服务器的错误码之外，本机自己产生的）。
public enum CaptureErrorCode {
    /// 401：等登录后继续。
    public static let unauthenticated = "UNAUTHENTICATED"
    /// 没连上服务器。
    public static let networkError = "NETWORK_ERROR"
    /// 本机的文件不见了（被系统清理或手动删除），再传也不会成功。
    public static let localFileMissing = "LOCAL_FILE_MISSING"
    /// 本机出错（如写上传请求体失败），稍后重试。
    public static let localError = "LOCAL_ERROR"
}

/// 一条待上传的记录：所有录入先写进本机队列，再按录入顺序一条条上传。
///
/// 幂等键在创建时生成，重试时不变，保证同一条记录重传多次服务器也只建一条。
public struct PendingCapture: Sendable, Equatable, Identifiable {
    /// 本地 ID（UUID）。
    public let id: String
    /// 幂等键（36 位 UUID，小写），重试时不变。
    public let idempotencyKey: String
    /// 内容。
    public let content: CaptureContent
    /// 用户记下的时间。
    public let capturedAt: Date
    /// 状态。
    public private(set) var status: CaptureStatus
    /// 连续失败了几次（决定退避时间；用户手动重试时清零）。
    public private(set) var attempts: Int
    /// 退避到什么时候；nil 表示马上可以传。
    public private(set) var nextAttemptAt: Date?
    /// 最近一次失败的错误码。
    public private(set) var lastErrorCode: String?
    /// 开始上传过几次（每次上传的标记，用来认出过期的上传结果）。
    public private(set) var uploadCount: Int
    /// 上传成功后服务器上的记录 ID。
    public private(set) var recordId: String?

    /// 新录入的一条。
    public static func new(id: String, idempotencyKey: String, content: CaptureContent, capturedAt: Date)
        -> PendingCapture
    {
        PendingCapture(
            id: id,
            idempotencyKey: idempotencyKey,
            content: content,
            capturedAt: capturedAt,
            status: .pending,
            attempts: 0,
            nextAttemptAt: nil,
            lastErrorCode: nil,
            uploadCount: 0,
            recordId: nil
        )
    }

    /// 创建（从本机数据库读回时用）。
    public init(
        id: String,
        idempotencyKey: String,
        content: CaptureContent,
        capturedAt: Date,
        status: CaptureStatus,
        attempts: Int,
        nextAttemptAt: Date?,
        lastErrorCode: String?,
        uploadCount: Int,
        recordId: String?
    ) {
        self.id = id
        self.idempotencyKey = idempotencyKey
        self.content = content
        self.capturedAt = capturedAt
        self.status = status
        self.attempts = attempts
        self.nextAttemptAt = nextAttemptAt
        self.lastErrorCode = lastErrorCode
        self.uploadCount = uploadCount
        self.recordId = recordId
    }

    // MARK: - 查询

    /// 现在可以上传：`pending` 且不在退避期。
    public func isDue(at now: Date) -> Bool {
        guard status == .pending else { return false }
        guard let nextAttemptAt else { return true }
        return nextAttemptAt <= now
    }

    /// 因为 401 暂停，等登录后继续。
    public var isWaitingForLogin: Bool {
        status == .pending && lastErrorCode == CaptureErrorCode.unauthenticated
    }

    /// 失败过、正在等退避到时再自动重试。
    public var isBackingOff: Bool {
        status == .pending && attempts > 0
    }

    /// 本次上传的标记（交给后台上传，结果回来时据此认出是不是这一次的）。
    public var uploadToken: String { String(uploadCount) }

    /// 文件（文字记录为 nil）。
    public var file: CaptureFile? {
        guard case .file(let file, _) = content else { return nil }
        return file
    }

    /// 时间线上显示成哪种记录（和网页版一致）：文字里只有一个链接时是链接；文件按类型分语音、图片、文件。
    public var displayKind: RecordKind {
        switch content {
        case .text(let text):
            return CaptureLink.isSingleLink(text) ? .link : .text
        case .file(let file, _):
            if file.mimeType.hasPrefix("audio/") { return .audio }
            if file.mimeType.hasPrefix("image/") { return .image }
            return .file
        }
    }

    /// 时间线上显示的标题（和网页版一致）：文字取前 40 个字；文件取附言，没有附言时用文件名。
    public var displayTitle: String {
        let text: String
        switch content {
        case .text(let value): text = value
        case .file(_, let caption): text = caption ?? ""
        }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            return String(trimmed.prefix(RecordItem.fallbackTitleLength))
        }
        return file?.uploadName ?? "文件"
    }

    // MARK: - 状态流转

    /// 开始上传：`pending` → `uploading`。
    public mutating func markUploading() throws {
        guard status == .pending else { throw CaptureTransitionError(status: status, action: "开始上传") }
        status = .uploading
        uploadCount += 1
    }

    /// 上传成功，服务器建好了记录。
    ///
    /// 除了 `done` 之外的任何状态都接受：后台上传的结果可能在 App 重启、记录被重新排队之后才回来，
    /// 只要服务器建好了记录就以它为准（再传一次也会因为幂等键得到同一条记录）。
    public mutating func markDone(recordId: String) throws {
        guard status != .done else { throw CaptureTransitionError(status: status, action: "标记为已上传") }
        status = .done
        self.recordId = recordId
        nextAttemptAt = nil
        lastErrorCode = nil
    }

    /// 上传失败：不可重试的错误码进入 `failed`；其它的回到 `pending`，按退避时间等下一次。
    ///
    /// - Parameters:
    ///   - code: 错误码（服务器的，或 ``CaptureErrorCode`` 里本机的）。
    ///   - now: 现在。
    ///   - policy: 退避规则。
    public mutating func recordFailure(code: String, now: Date, policy: CaptureRetryPolicy = .standard) throws {
        guard status == .uploading else { throw CaptureTransitionError(status: status, action: "记录失败") }
        lastErrorCode = code
        if CaptureRules.isPermanentFailure(code: code) {
            status = .failed
            nextAttemptAt = nil
            return
        }
        attempts += 1
        status = .pending
        nextAttemptAt = now.addingTimeInterval(policy.delay(afterAttempt: attempts))
    }

    /// 上传被打断（取消、App 被结束、退出登录）：回到 `pending`，不算失败次数。
    public mutating func markInterrupted() throws {
        guard status == .uploading else { throw CaptureTransitionError(status: status, action: "中断上传") }
        status = .pending
    }

    /// 401：回到 `pending`，等登录后继续，不算失败次数。
    public mutating func markNeedsLogin() throws {
        guard status == .uploading else { throw CaptureTransitionError(status: status, action: "等待登录") }
        status = .pending
        lastErrorCode = CaptureErrorCode.unauthenticated
    }

    /// 用户点「重试」：失败的、退避中的都马上重新排队，失败次数清零。
    public mutating func resetForRetry() throws {
        guard status == .pending || status == .failed else {
            throw CaptureTransitionError(status: status, action: "重试")
        }
        status = .pending
        attempts = 0
        nextAttemptAt = nil
        lastErrorCode = nil
    }
}
