import Foundation

/// 界面上的中文日期写法（和网页版 `format-date.ts` 一致）。
///
/// 所有函数都按传入的时区显示：界面用用户时区（`/auth/me` 返回的，取不到时用手机时区）。
/// 不依赖系统语言设置，手机设成英文也显示中文。
public enum DisplayDate {
    private static let weekdays = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]

    /// 某时区的公历。
    public static func calendar(in timeZone: TimeZone) -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        calendar.locale = Locale(identifier: "zh_CN")
        return calendar
    }

    /// 两个时间在某时区下相差的日历天数（`date` 减 `reference`）：同一天为 0，`date` 是昨天为 -1。
    public static func dayDifference(_ date: Date, from reference: Date, in timeZone: TimeZone) -> Int {
        let calendar = calendar(in: timeZone)
        let start = calendar.startOfDay(for: reference)
        let end = calendar.startOfDay(for: date)
        return calendar.dateComponents([.day], from: start, to: end).day ?? 0
    }

    /// 按天分组用的键：`2026-12-14`。
    public static func dayKey(_ date: Date, in timeZone: TimeZone) -> String {
        let parts = calendar(in: timeZone).dateComponents([.year, .month, .day], from: date)
        return "\(pad(parts.year ?? 0, 4))-\(pad(parts.month ?? 0))-\(pad(parts.day ?? 0))"
    }

    /// 月份键：`2026-12`（用量统计的查询参数）。
    public static func monthKey(_ date: Date, in timeZone: TimeZone) -> String {
        let parts = calendar(in: timeZone).dateComponents([.year, .month], from: date)
        return "\(pad(parts.year ?? 0, 4))-\(pad(parts.month ?? 0))"
    }

    /// 星期：`周一`。
    public static func weekday(_ date: Date, in timeZone: TimeZone) -> String {
        let index = (calendar(in: timeZone).component(.weekday, from: date) - 1) % 7
        return weekdays[max(index, 0)]
    }

    /// 钟点：`14:05`。
    public static func time(_ date: Date, in timeZone: TimeZone) -> String {
        let parts = calendar(in: timeZone).dateComponents([.hour, .minute], from: date)
        return "\(pad(parts.hour ?? 0)):\(pad(parts.minute ?? 0))"
    }

    /// 日期：今年是 `12月14日`，其它年份是 `2025年12月14日`。
    public static func date(_ date: Date, now: Date = Date(), in timeZone: TimeZone) -> String {
        let calendar = calendar(in: timeZone)
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        let monthDay = "\(parts.month ?? 0)月\(parts.day ?? 0)日"
        guard parts.year != calendar.component(.year, from: now) else { return monthDay }
        return "\(parts.year ?? 0)年\(monthDay)"
    }

    /// 时间线按天分组的标题：`今天`、`昨天`、`12月14日 周一`、`2025年12月14日 周日`。
    public static func dayHeader(_ date: Date, now: Date = Date(), in timeZone: TimeZone) -> String {
        switch dayDifference(date, from: now, in: timeZone) {
        case 0: return "今天"
        case -1: return "昨天"
        default: return "\(Self.date(date, now: now, in: timeZone)) \(weekday(date, in: timeZone))"
        }
    }

    /// 简短的日期时间（记录的时间、提醒时间）：
    /// `今天 14:05`、`昨天 14:05`、`明天 09:00`、一周内的将来 `周五 19:00`、`12月14日 14:05`、`2025年12月14日 14:05`。
    public static func shortDateTime(_ date: Date, now: Date = Date(), in timeZone: TimeZone) -> String {
        let clock = time(date, in: timeZone)
        switch dayDifference(date, from: now, in: timeZone) {
        case 0: return "今天 \(clock)"
        case -1: return "昨天 \(clock)"
        case 1: return "明天 \(clock)"
        case 2..<7: return "\(weekday(date, in: timeZone)) \(clock)"
        default: return "\(Self.date(date, now: now, in: timeZone)) \(clock)"
        }
    }

    /// 完整的日期时间：`2026年12月14日 14:05`。
    public static func dateTime(_ date: Date, in timeZone: TimeZone) -> String {
        let parts = calendar(in: timeZone).dateComponents([.year, .month, .day], from: date)
        return "\(parts.year ?? 0)年\(parts.month ?? 0)月\(parts.day ?? 0)日 \(time(date, in: timeZone))"
    }

    private static func pad(_ value: Int, _ width: Int = 2) -> String {
        let text = String(value)
        return text.count >= width ? text : String(repeating: "0", count: width - text.count) + text
    }
}
