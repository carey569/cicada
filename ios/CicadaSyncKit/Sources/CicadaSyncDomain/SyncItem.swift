import Foundation

/// 一张照片在本地同步队列里的状态。
///
/// 正常流转：`pending` → `exported` → `uploading` → `done`。
/// 格式不支持、文件太大等不会再上传的情况进入 `skipped`；重试次数用完进入 `failed`。
public enum SyncStatus: String, Sendable, CaseIterable {
    /// 已经发现，还没导出原图。
    case pending
    /// 原图已经导出到缓存目录，等待交给系统后台上传。
    case exported
    /// 已经交给系统后台上传，等待结果。
    case uploading
    /// 服务器上已经有这张照片（新建的、本来就有的，或在 Cicada 里删过的）。
    case done
    /// 不会再上传：格式不支持、文件太大、服务器拒收。
    case skipped
    /// 重试次数用完，需要用户手动重试。
    case failed

    /// 还有工作要做（等导出、等上传、正在上传）。
    public var isOutstanding: Bool {
        switch self {
        case .pending, .exported, .uploading: true
        case .done, .skipped, .failed: false
        }
    }
}

/// 服务器对一次上传的答复（`PUT /api/v1/photo-sync/assets/{key}` 的 `data.status`）。
public enum ServerStatus: String, Sendable {
    /// 新建了记录。
    case created
    /// 服务器已经有这张照片。
    case exists
    /// 这张照片在 Cicada 里删过，不再接收。
    case skipped
}

/// 导出到缓存目录的原图。
public struct ExportedOriginal: Sendable, Equatable {
    /// 缓存目录里的文件名。
    public let cacheFileName: String
    /// 原文件名（如 `IMG_1234.HEIC`），上传时带给服务器。
    public let fileName: String
    /// MIME 类型，只会是服务器接收的 6 种之一。
    public let mimeType: String
    /// 文件字节数。
    public let byteCount: Int64

    /// 创建。
    public init(cacheFileName: String, fileName: String, mimeType: String, byteCount: Int64) {
        self.cacheFileName = cacheFileName
        self.fileName = fileName
        self.mimeType = mimeType
        self.byteCount = byteCount
    }
}

/// 不允许的状态变化。
public struct InvalidTransitionError: Error, Equatable, CustomStringConvertible {
    /// 当前状态。
    public let from: SyncStatus
    /// 想做的操作。
    public let action: String

    /// 创建。
    public init(from: SyncStatus, action: String) {
        self.from = from
        self.action = action
    }

    public var description: String { "同步项处于 \(from.rawValue)，不能\(action)" }
}

/// 同步队列里的一张照片。状态变化只通过下面的方法进行，非法变化抛 ``InvalidTransitionError``。
public struct SyncItem: Sendable, Equatable {
    /// 服务器认的 key：`localIdentifier` 的 sha256 前 32 个十六进制字符。
    public let key: String
    /// PhotoKit 的 `localIdentifier`。
    public let localIdentifier: String
    /// 照片的创建时间（拍摄时间）；PhotoKit 没给时为 nil。
    public let createdAt: Date?
    /// 是否历史照片：创建时间早于第一次打开自动同步的时间。
    public let isBackfill: Bool
    /// 当前状态。
    public private(set) var status: SyncStatus
    /// 已经失败的次数。
    public private(set) var attempts: Int
    /// 退避期间，早于这个时间不再尝试。
    public private(set) var nextAttemptAt: Date?
    /// 最近一次失败或跳过的原因（给用户看）。
    public private(set) var lastError: String?
    /// 是否已经问过服务器有没有这张照片（重装 App 后避免重复上传）。
    public private(set) var lookedUp: Bool
    /// 已导出的原图；只在 `exported`、`uploading` 时有值。
    public private(set) var export: ExportedOriginal?
    /// 服务器上的记录 ID。
    public private(set) var recordId: String?
    /// 服务器的答复。
    public private(set) var serverStatus: ServerStatus?
    /// 最后修改时间。
    public private(set) var updatedAt: Date

    /// 从存储恢复（字段原样传入，不做校验）。
    public init(
        key: String,
        localIdentifier: String,
        createdAt: Date?,
        isBackfill: Bool,
        status: SyncStatus,
        attempts: Int,
        nextAttemptAt: Date?,
        lastError: String?,
        lookedUp: Bool,
        export: ExportedOriginal?,
        recordId: String?,
        serverStatus: ServerStatus?,
        updatedAt: Date
    ) {
        self.key = key
        self.localIdentifier = localIdentifier
        self.createdAt = createdAt
        self.isBackfill = isBackfill
        self.status = status
        self.attempts = attempts
        self.nextAttemptAt = nextAttemptAt
        self.lastError = lastError
        self.lookedUp = lookedUp
        self.export = export
        self.recordId = recordId
        self.serverStatus = serverStatus
        self.updatedAt = updatedAt
    }

    /// 扫描相册时新发现的照片。
    ///
    /// - Parameters:
    ///   - syncStartedAt: 第一次打开自动同步的时间；创建时间早于它（或没有创建时间）的算历史照片。
    public static func discovered(
        key: String,
        localIdentifier: String,
        createdAt: Date?,
        syncStartedAt: Date,
        now: Date
    ) -> SyncItem {
        let isBackfill = createdAt.map { $0 < syncStartedAt } ?? true
        return SyncItem(
            key: key,
            localIdentifier: localIdentifier,
            createdAt: createdAt,
            isBackfill: isBackfill,
            status: .pending,
            attempts: 0,
            nextAttemptAt: nil,
            lastError: nil,
            lookedUp: false,
            export: nil,
            recordId: nil,
            serverStatus: nil,
            updatedAt: now
        )
    }

    /// 现在是否可以尝试（不在退避期内）。
    public func isDue(at now: Date) -> Bool {
        guard let nextAttemptAt else { return true }
        return nextAttemptAt <= now
    }

    /// 问过服务器：服务器已经有了就直接完成，否则等导出。
    public mutating func markLookedUp(known: Bool, now: Date) throws {
        guard status == .pending else { throw InvalidTransitionError(from: status, action: "记录查询结果") }
        lookedUp = true
        if known {
            status = .done
            serverStatus = .exists
        }
        updatedAt = now
    }

    /// 原图已导出到缓存目录。
    public mutating func markExported(_ original: ExportedOriginal, now: Date) throws {
        guard status == .pending else { throw InvalidTransitionError(from: status, action: "标记为已导出") }
        status = .exported
        export = original
        updatedAt = now
    }

    /// 已交给系统后台上传。
    public mutating func markUploading(now: Date) throws {
        guard status == .exported, export != nil else {
            throw InvalidTransitionError(from: status, action: "开始上传")
        }
        status = .uploading
        updatedAt = now
    }

    /// 服务器已经有这张照片。上传结果可能在本地状态被改回 `pending` / `exported` 之后才到，所以都接受。
    public mutating func markDone(serverStatus: ServerStatus, recordId: String?, now: Date) throws {
        guard status.isOutstanding else { throw InvalidTransitionError(from: status, action: "标记为完成") }
        status = .done
        self.serverStatus = serverStatus
        self.recordId = recordId
        export = nil
        nextAttemptAt = nil
        lastError = nil
        updatedAt = now
    }

    /// 不会再上传（格式不支持、文件太大、服务器拒收）。
    public mutating func markSkipped(reason: String, now: Date) throws {
        guard status.isOutstanding else { throw InvalidTransitionError(from: status, action: "标记为跳过") }
        status = .skipped
        lastError = reason
        export = nil
        nextAttemptAt = nil
        updatedAt = now
    }

    /// 一次可以重试的失败：次数加一并退避；次数用完进入 `failed`。
    ///
    /// 导出过的原图保留（回到 `exported`，下次直接重传），没导出过的回到 `pending`。
    public mutating func recordFailure(reason: String, now: Date, policy: RetryPolicy) throws {
        guard status.isOutstanding else { throw InvalidTransitionError(from: status, action: "记录失败") }
        attempts += 1
        lastError = reason
        updatedAt = now
        if attempts >= policy.maxAttempts {
            status = .failed
            export = nil
            nextAttemptAt = nil
            return
        }
        status = export == nil ? .pending : .exported
        nextAttemptAt = now.addingTimeInterval(policy.delay(afterAttempt: attempts))
    }

    /// 上传被取消或令牌失效：回到 `exported`，不算失败次数。
    public mutating func revertUpload(now: Date) throws {
        guard status == .uploading else { throw InvalidTransitionError(from: status, action: "撤回上传") }
        status = .exported
        updatedAt = now
    }

    /// 丢掉已导出的原图，回到 `pending`（关闭同步时清理缓存）。
    public mutating func discardExport(now: Date) throws {
        guard status == .exported || status == .uploading else {
            throw InvalidTransitionError(from: status, action: "丢弃导出的原图")
        }
        status = .pending
        export = nil
        updatedAt = now
    }

    /// 用户手动重试失败的照片：清零次数，回到 `pending`。
    public mutating func retry(now: Date) throws {
        guard status == .failed else { throw InvalidTransitionError(from: status, action: "重试") }
        status = .pending
        attempts = 0
        nextAttemptAt = nil
        lastError = nil
        export = nil
        updatedAt = now
    }
}
