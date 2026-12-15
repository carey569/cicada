import Foundation

/// App 签名的到期时间（免费 Apple ID 签名 7 天到期，到期后 App 打不开、相册同步也会停）。
///
/// 到期时间来自 App 包里 `embedded.mobileprovision` 的 `ExpirationDate`；每次重新安装都会变。
public struct SigningExpiry: Sendable, Equatable {
    /// 提前多久提醒（秒）：到期前一天。
    public static let reminderLeadTime: TimeInterval = 86_400

    /// 提醒的标题。
    public static let reminderTitle = "Cicada 的签名明天到期"

    /// 怎么续期（「我」页签名一节的说明）。
    public static let renewalHint =
        "免费签名 7 天到期，到期后 App 打不开，相册同步也会停。到期前用数据线把 iPhone 连到 Mac，在 Xcode 里重新运行一次 Cicada 即可，登录状态和同步进度都会保留。"

    /// 到期时间。
    public let expiresAt: Date

    /// 创建。
    public init(expiresAt: Date) {
        self.expiresAt = expiresAt
    }

    /// 已经到期。
    public func isExpired(now: Date) -> Bool {
        now >= expiresAt
    }

    /// 还剩几天（按用户时区的日历天数）：到期日是今天为 0，明天为 1；已经到期也是 0。
    public func daysLeft(now: Date, in timeZone: TimeZone) -> Int {
        max(0, DisplayDate.dayDifference(expiresAt, from: now, in: timeZone))
    }

    /// 剩不到一天（今天或明天到期，或者已经到期），界面上要醒目一点。
    public func isUrgent(now: Date, in timeZone: TimeZone) -> Bool {
        isExpired(now: now) || daysLeft(now: now, in: timeZone) <= 1
    }

    /// 「我」页的一行：`签名 12月22日 15:29 到期（还剩 7 天）`；明天、今天到期写「明天」「今天」；到期了写「已到期」。
    public func summary(now: Date, in timeZone: TimeZone) -> String {
        let when = "\(DisplayDate.date(expiresAt, now: now, in: timeZone)) \(DisplayDate.time(expiresAt, in: timeZone))"
        if isExpired(now: now) {
            return "签名 \(when) 已到期"
        }
        let days = daysLeft(now: now, in: timeZone)
        let remaining: String
        switch days {
        case 0: remaining = "今天"
        case 1: remaining = "明天"
        default: remaining = "还剩 \(days) 天"
        }
        return "签名 \(when) 到期（\(remaining)）"
    }

    /// 什么时候提醒：到期前一天的同一时刻；这个时刻已经过了（剩不到一天）时为 nil，不再提醒。
    public func reminderDate(now: Date) -> Date? {
        let date = expiresAt.addingTimeInterval(-Self.reminderLeadTime)
        return date > now ? date : nil
    }

    /// 提醒的正文：到期时刻和重新安装的办法。
    public func reminderBody(in timeZone: TimeZone) -> String {
        "签名明天 \(DisplayDate.time(expiresAt, in: timeZone)) 到期，到期后 App 打不开，相册同步也会停。"
            + "用数据线把 iPhone 连到 Mac，在 Xcode 里选这台 iPhone，重新运行一次 Cicada（⌘R）即可，登录状态和同步进度都会保留。"
    }
}
