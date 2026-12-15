import Foundation

/// 设备令牌的权限范围。
public enum DeviceScope: String, Sendable, Codable {
    /// 能调用全部接口（原生 App）。
    case app
    /// 只能同步照片（旧版「Cicada 同步」）。
    case photoSync = "photo_sync"

    /// 界面上的名字（和网页版一致）。
    public var label: String {
        switch self {
        case .app: "App"
        case .photoSync: "仅相册同步"
        }
    }
}

/// 一台用设备令牌登录的设备（「我」页的设备列表）。
public struct Device: Sendable, Equatable, Identifiable {
    /// 开着自动同步、超过这么多天没同步就算同步停了（和服务器一致）。
    public static let syncIdleThresholdDays = 3

    /// 设备 ID。
    public let id: String
    /// 设备名。
    public let name: String
    /// 权限范围。
    public let scope: DeviceScope
    /// 登录时间。
    public let createdAt: Date
    /// 最近一次使用令牌的时间。
    public let lastUsedAt: Date?
    /// App 里的「自动同步」是否开着。
    public let photoSyncEnabled: Bool
    /// 最近一次同步照片的时间。
    public let photoSyncSeenAt: Date?
    /// 是不是本机。
    public let isCurrent: Bool

    /// 创建。
    public init(
        id: String,
        name: String,
        scope: DeviceScope,
        createdAt: Date,
        lastUsedAt: Date?,
        photoSyncEnabled: Bool,
        photoSyncSeenAt: Date?,
        isCurrent: Bool
    ) {
        self.id = id
        self.name = name
        self.scope = scope
        self.createdAt = createdAt
        self.lastUsedAt = lastUsedAt
        self.photoSyncEnabled = photoSyncEnabled
        self.photoSyncSeenAt = photoSyncSeenAt
        self.isCurrent = isCurrent
    }

    /// 同步停了几天：开着自动同步、超过 3 天没同步时返回天数，其它情况返回 nil（和网页版一致）。
    public func photoSyncIdleDays(now: Date) -> Int? {
        guard photoSyncEnabled else { return nil }
        let since = photoSyncSeenAt ?? createdAt
        let days = Int((now.timeIntervalSince(since) / 86_400).rounded(.down))
        return days >= Self.syncIdleThresholdDays ? days : nil
    }
}

/// 当前登录状态（`GET /auth/me`）。
public struct SessionInfo: Sendable, Equatable {
    /// 用户时区（IANA 名称），如 `Asia/Shanghai`。
    public let timeZoneIdentifier: String
    /// 会话过期时间；设备令牌没有（30 天不用才失效）。
    public let expiresAt: Date?

    /// 创建。
    public init(timeZoneIdentifier: String, expiresAt: Date?) {
        self.timeZoneIdentifier = timeZoneIdentifier
        self.expiresAt = expiresAt
    }

    /// 用户时区；名字无效时为 nil（调用方用手机时区）。
    public var timeZone: TimeZone? { TimeZone(identifier: timeZoneIdentifier) }
}
