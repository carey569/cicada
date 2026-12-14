import Foundation

/// 失败重试策略：指数退避，次数用完进入 `failed`。
public struct RetryPolicy: Sendable, Equatable {
    /// 最多尝试几次（含第一次）。
    public let maxAttempts: Int
    /// 第一次失败后等多久。
    public let baseDelay: TimeInterval
    /// 最长等多久。
    public let maxDelay: TimeInterval

    /// 默认：最多 5 次，30 秒起每次翻倍，最长 1 小时。
    public static let standard = RetryPolicy(maxAttempts: 5, baseDelay: 30, maxDelay: 3600)

    /// 创建。
    public init(maxAttempts: Int, baseDelay: TimeInterval, maxDelay: TimeInterval) {
        self.maxAttempts = maxAttempts
        self.baseDelay = baseDelay
        self.maxDelay = maxDelay
    }

    /// 第 `attempt` 次失败（从 1 开始）之后要等的秒数。
    public func delay(afterAttempt attempt: Int) -> TimeInterval {
        let exponent = Double(max(attempt - 1, 0))
        return min(baseDelay * pow(2, exponent), maxDelay)
    }
}

/// 同步的数量限制。
public struct SyncLimits: Sendable, Equatable {
    /// 缓存目录里已导出、还没传完的文件最多几个。
    public let maxCachedFiles: Int
    /// 缓存目录里已导出、还没传完的文件最多多少字节。
    public let maxCachedBytes: Int64
    /// 一次问服务器最多几个 key（接口上限 500）。
    public let lookupBatchSize: Int
    /// 调试开关「只同步最近 N 张」的 N。
    public let recentOnlyCount: Int

    /// 默认：50 个或 1 GB；每次查询 500 个；调试只同步最近 20 张。
    public static let standard = SyncLimits(
        maxCachedFiles: 50,
        maxCachedBytes: 1 << 30,
        lookupBatchSize: 500,
        recentOnlyCount: 20
    )

    /// 创建。
    public init(maxCachedFiles: Int, maxCachedBytes: Int64, lookupBatchSize: Int, recentOnlyCount: Int) {
        self.maxCachedFiles = maxCachedFiles
        self.maxCachedBytes = maxCachedBytes
        self.lookupBatchSize = lookupBatchSize
        self.recentOnlyCount = recentOnlyCount
    }
}

/// 缓存目录的占用（`exported` 和 `uploading` 的原图）。
public struct CacheUsage: Sendable, Equatable {
    /// 文件个数。
    public let files: Int
    /// 字节数。
    public let bytes: Int64

    /// 创建。
    public init(files: Int, bytes: Int64) {
        self.files = files
        self.bytes = bytes
    }

    /// 还能不能再导出一张。
    public func hasRoom(within limits: SyncLimits) -> Bool {
        files < limits.maxCachedFiles && bytes < limits.maxCachedBytes
    }
}

/// 相册访问权限。
public enum PhotoAccess: String, Sendable {
    /// 还没问过。
    case notDetermined
    /// 拒绝或受家长控制限制。
    case denied
    /// 只授权了部分照片：只同步授权的那些。
    case limited
    /// 完全访问。
    case full

    /// 能不能读相册。
    public var canRead: Bool { self == .limited || self == .full }
}

/// 现在不能同步的原因，按优先级排列。
public enum SyncBlocker: String, Sendable, Equatable {
    /// 还没登录。
    case notSignedIn
    /// 令牌失效或被撤销，需要重新登录。
    case needsReauth
    /// 没有相册权限。
    case noPhotoAccess
    /// 「自动同步」开关关着。
    case disabled
    /// 不在 Wi-Fi 下（或者是个人热点、低数据模式）。
    case waitingForWiFi
}

/// 判断现在能不能导出、上传所需的全部条件。
public struct SyncConditions: Sendable, Equatable {
    /// 「自动同步」开关。
    public let enabled: Bool
    /// 有没有设备令牌。
    public let signedIn: Bool
    /// 服务器说令牌无效。
    public let needsReauth: Bool
    /// 相册权限。
    public let photoAccess: PhotoAccess
    /// 是否在 Wi-Fi 下，且不是昂贵网络或受限网络。
    public let onUnmeteredWiFi: Bool

    /// 创建。
    public init(enabled: Bool, signedIn: Bool, needsReauth: Bool, photoAccess: PhotoAccess, onUnmeteredWiFi: Bool) {
        self.enabled = enabled
        self.signedIn = signedIn
        self.needsReauth = needsReauth
        self.photoAccess = photoAccess
        self.onUnmeteredWiFi = onUnmeteredWiFi
    }

    /// 第一个不满足的条件；全部满足时返回 nil。
    public var blocker: SyncBlocker? {
        if !signedIn { return .notSignedIn }
        if needsReauth { return .needsReauth }
        if !photoAccess.canRead { return .noPhotoAccess }
        if !enabled { return .disabled }
        if !onUnmeteredWiFi { return .waitingForWiFi }
        return nil
    }
}

/// 服务器接收的图片类型（与后端约定一致）。
public enum UploadableImageType {
    /// MIME 类型 → 常用扩展名。
    public static let extensions: [String: String] = [
        "image/heic": "heic",
        "image/heif": "heif",
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/gif": "gif",
        "image/webp": "webp",
    ]

    /// 是否接收这个 MIME 类型。
    public static func accepts(mimeType: String) -> Bool {
        extensions[mimeType.lowercased()] != nil
    }
}
