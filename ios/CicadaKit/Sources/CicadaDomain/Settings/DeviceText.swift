import Foundation

extension Device {
    /// 设备列表的顺序：本机在最前面，其它按服务器给的顺序。
    public static func displayOrder(_ devices: [Device]) -> [Device] {
        devices.filter(\.isCurrent) + devices.filter { !$0.isCurrent }
    }

    /// 最近使用：`最近使用 今天 14:05`；还没用过时 `12月14日 14:05 登录，还没用过`。
    public func usageText(now: Date, in timeZone: TimeZone) -> String {
        if let lastUsedAt {
            return "最近使用 \(DisplayDate.shortDateTime(lastUsedAt, now: now, in: timeZone))"
        }
        return "\(DisplayDate.shortDateTime(createdAt, now: now, in: timeZone)) 登录，还没用过"
    }

    /// 相册同步的状态（和网页版「iPhone App」一节一致）。
    public func syncText(now: Date, in timeZone: TimeZone) -> String {
        guard photoSyncEnabled else { return "没开自动同步" }
        guard let photoSyncSeenAt else { return "自动同步开着，还没有同步过" }
        return "自动同步开着，最近同步 \(DisplayDate.shortDateTime(photoSyncSeenAt, now: now, in: timeZone))"
    }

    /// 同步停了的提示：开着自动同步、超过 3 天没同步时才有，其它情况为 nil。
    public func idleWarning(now: Date) -> String? {
        guard let days = photoSyncIdleDays(now: now) else { return nil }
        if isCurrent {
            return "已经 \(days) 天没有同步：连上 Wi-Fi 后打开「相册同步」看看"
        }
        return "已经 \(days) 天没有同步：可能是签名过期了（免费签名 7 天要用 Xcode 重新安装），或者 App 被划掉了，打开 App 看看"
    }
}
