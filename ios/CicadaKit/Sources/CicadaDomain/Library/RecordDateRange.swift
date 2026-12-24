import Foundation

/// 库的时间筛选：不限、最近 7 天、最近 30 天、自定义（和网页版 `DateRangeFilter` 一致）。
///
/// 按用户时区换算成查询用的 `[since, until)`：起点是那天的 0 点，终点是结束那天的次日 0 点。
public enum RecordDateRange: Sendable, Hashable {
    /// 不限。
    case all
    /// 最近 7 天（含今天）。
    case last7Days
    /// 最近 30 天（含今天）。
    case last30Days
    /// 自定义：`start` 那天到 `end` 那天（都含）。两个时间只看是哪一天（按换算时给的时区）。
    case custom(start: Date, end: Date)

    /// 自定义的初值：最近 7 天（6 天前到今天），和网页版切到「自定义」时一致。
    public static func defaultCustom(now: Date = Date(), in timeZone: TimeZone) -> RecordDateRange {
        let calendar = DisplayDate.calendar(in: timeZone)
        let start = calendar.date(byAdding: .day, value: -6, to: now) ?? now
        return .custom(start: start, end: now)
    }

    /// 是不是不限。
    public var isAll: Bool { self == .all }

    /// 换算成查询的起止时间（用户时区的日界）。
    public func bounds(now: Date = Date(), in timeZone: TimeZone) -> RecordDateBounds {
        let calendar = DisplayDate.calendar(in: timeZone)
        switch self {
        case .all:
            return RecordDateBounds(since: nil, until: nil)
        case .last7Days:
            return RecordDateBounds(since: Self.startOfDay(now, daysAgo: 6, calendar: calendar), until: nil)
        case .last30Days:
            return RecordDateBounds(since: Self.startOfDay(now, daysAgo: 29, calendar: calendar), until: nil)
        case .custom(let start, let end):
            let first = min(start, end)
            let last = max(start, end)
            let lastDay = calendar.startOfDay(for: last)
            return RecordDateBounds(
                since: calendar.startOfDay(for: first),
                until: calendar.date(byAdding: .day, value: 1, to: lastDay) ?? lastDay
            )
        }
    }

    /// 筛选条上的写法：`不限`、`最近 7 天`、`最近 30 天`、`12月1日 – 12月7日`（同一天只写一天）。
    public func title(now: Date = Date(), in timeZone: TimeZone) -> String {
        switch self {
        case .all:
            return "不限"
        case .last7Days:
            return "最近 7 天"
        case .last30Days:
            return "最近 30 天"
        case .custom(let start, let end):
            let first = min(start, end)
            let last = max(start, end)
            let from = DisplayDate.date(first, now: now, in: timeZone)
            guard DisplayDate.dayKey(first, in: timeZone) != DisplayDate.dayKey(last, in: timeZone) else {
                return from
            }
            return "\(from) – \(DisplayDate.date(last, now: now, in: timeZone))"
        }
    }

    private static func startOfDay(_ now: Date, daysAgo: Int, calendar: Calendar) -> Date {
        let today = calendar.startOfDay(for: now)
        return calendar.date(byAdding: .day, value: -daysAgo, to: today) ?? today
    }
}

/// 时间筛选换算出的查询范围 `[since, until)`；nil 表示那一头不限。
public struct RecordDateBounds: Sendable, Equatable {
    /// 记下时间不早于。
    public let since: Date?
    /// 记下时间早于。
    public let until: Date?

    /// 创建。
    public init(since: Date?, until: Date?) {
        self.since = since
        self.until = until
    }
}

extension RecordKind {
    /// 库里类型筛选的顺序（和网页版一致）：文字、语音、链接、图片、文件。
    public static let libraryFilterOrder: [RecordKind] = [.text, .audio, .link, .image, .file]

    /// 类型的图标（SF Symbols 名字）。
    public var symbolName: String {
        switch self {
        case .text: "text.alignleft"
        case .link: "link"
        case .audio: "waveform"
        case .image: "photo"
        case .file: "doc"
        case .insight: "sparkles"
        }
    }
}
