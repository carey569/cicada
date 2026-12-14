import CicadaSyncDomain
import Foundation

/// 设备令牌和它对应的服务器（存在钥匙串里）。
public struct Credential: Sendable, Equatable, Codable {
    /// 服务器地址，如 `https://cicada.agentai.ac.cn`。
    public let server: URL
    /// 设备令牌（`Authorization: Bearer`）。
    public let token: String
    /// 服务器上的设备 ID。
    public let deviceId: String
    /// 设备名。
    public let deviceName: String

    /// 创建。
    public init(server: URL, token: String, deviceId: String, deviceName: String) {
        self.server = server
        self.token = token
        self.deviceId = deviceId
        self.deviceName = deviceName
    }
}

/// 扫描相册得到的一张图片（只有标识符和创建时间，不读图片内容）。
public struct DiscoveredAsset: Sendable, Equatable {
    /// PhotoKit 的 `localIdentifier`。
    public let localIdentifier: String
    /// 创建时间。
    public let createdAt: Date?

    /// 创建。
    public init(localIdentifier: String, createdAt: Date?) {
        self.localIdentifier = localIdentifier
        self.createdAt = createdAt
    }
}

/// 上次扫描以来相册的变化。
public struct PhotoChanges: Sendable, Equatable {
    /// 新增的图片。
    public let inserted: [DiscoveredAsset]
    /// 删除的 `localIdentifier`。
    public let deleted: Set<String>
    /// 下次从这里继续的变更令牌。
    public let token: Data

    /// 创建。
    public init(inserted: [DiscoveredAsset], deleted: Set<String>, token: Data) {
        self.inserted = inserted
        self.deleted = deleted
        self.token = token
    }
}

/// 交给系统后台上传的一张原图。
public struct UploadJob: Sendable, Equatable {
    /// 服务器认的 key。
    public let key: String
    /// 缓存目录里的原图。
    public let fileURL: URL
    /// MIME 类型。
    public let mimeType: String
    /// 原文件名。
    public let fileName: String
    /// 拍摄时间。
    public let takenAt: Date?
    /// 是否历史照片（服务器把识别放到非高峰时段）。
    public let isBackfill: Bool

    /// 创建。
    public init(key: String, fileURL: URL, mimeType: String, fileName: String, takenAt: Date?, isBackfill: Bool) {
        self.key = key
        self.fileURL = fileURL
        self.mimeType = mimeType
        self.fileName = fileName
        self.takenAt = takenAt
        self.isBackfill = isBackfill
    }
}

/// 一次上传的结果（由上传适配器按 HTTP 状态和响应体归类）。
public enum UploadOutcome: Sendable, Equatable {
    /// 服务器已经有了这张照片。
    case uploaded(ServerStatus, recordId: String?)
    /// 服务器拒收，重试也没用（413、415、400）。
    case rejected(code: String, message: String)
    /// 令牌无效或被撤销（401）：暂停同步，等用户重新登录。
    case unauthorized
    /// 可以重试的失败（409、5xx、网络错误等）。
    case retryable(reason: String)
    /// 上传被取消（关闭同步、退出登录时）。
    case cancelled
}

/// 界面上显示的同步阶段。
public enum SyncPhase: Sendable, Equatable {
    /// 还没登录。
    case notSignedIn
    /// 令牌失效，需要重新登录。
    case needsReauth
    /// 没有相册权限。
    case noPhotoAccess
    /// 「自动同步」关着。
    case paused
    /// 有照片要传，但不在 Wi-Fi 下。
    case waitingForWiFi
    /// 正在扫描或导出。
    case syncing
    /// 原图已经交给系统，正在后台上传。
    case uploading
    /// 还有照片没传，等下次同步（打开 App、后台任务）或退避结束。
    case queued
    /// 全部同步完了。
    case upToDate
}

/// 同步状态的快照（给界面和后台任务的进度用）。
public struct SyncSnapshot: Sendable, Equatable {
    /// 当前阶段。
    public let phase: SyncPhase
    /// 队列里的图片总数。
    public let total: Int
    /// 已完成。
    public let done: Int
    /// 还没完成（待导出、待上传、上传中）。
    public let remaining: Int
    /// 正在上传。
    public let uploading: Int
    /// 重试次数用完的。
    public let failed: Int
    /// 跳过的（格式不支持等）。
    public let skipped: Int
    /// 最近一次有照片传完的时间。
    public let lastSuccessAt: Date?
    /// 「自动同步」开关。
    public let enabled: Bool
    /// 调试开关「只同步最近 20 张」。
    public let recentOnly: Bool
    /// 当前登录的设备。
    public let credential: Credential?

    /// 创建。
    public init(
        phase: SyncPhase,
        total: Int,
        done: Int,
        remaining: Int,
        uploading: Int,
        failed: Int,
        skipped: Int,
        lastSuccessAt: Date?,
        enabled: Bool,
        recentOnly: Bool,
        credential: Credential?
    ) {
        self.phase = phase
        self.total = total
        self.done = done
        self.remaining = remaining
        self.uploading = uploading
        self.failed = failed
        self.skipped = skipped
        self.lastSuccessAt = lastSuccessAt
        self.enabled = enabled
        self.recentOnly = recentOnly
        self.credential = credential
    }
}

/// 一次同步跑到哪儿停下的。
public enum SyncRunResult: Sendable, Equatable {
    /// 现在没有能做的了（都交给系统上传了，或者都完成了）。
    case idle
    /// 条件不满足。
    case blocked(SyncBlocker)
    /// 被取消（后台时间用完、用户在系统界面里停止）。
    case cancelled
    /// 已经有一次同步在跑，这次只做了扫描。
    case alreadyRunning
    /// 出错停下（本地存储、相册读取等，原因写进日志）。
    case failed(String)
}

/// 同步怎么跑。
public enum SyncMode: Sendable, Equatable {
    /// 把能导出的导出、交给系统上传就返回（前台、后台刷新）。
    case untilIdle
    /// 一直跑到所有照片都传完，缓存满了就等上传腾出空间（补传、后台处理任务）。
    case drain
}
