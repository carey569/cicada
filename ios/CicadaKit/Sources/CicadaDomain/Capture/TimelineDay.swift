import Foundation

/// 「记」时间线上的一天。
public struct TimelineDay: Sendable, Equatable, Identifiable {
    /// 日期键：`2026-12-15`。
    public let key: String
    /// 标题：`今天`、`昨天`、`12月14日 周一`。
    public let title: String
    /// 这一天的记录（新的在上）。
    public let records: [RecordItem]

    public var id: String { key }

    /// 创建。
    public init(key: String, title: String, records: [RecordItem]) {
        self.key = key
        self.title = title
        self.records = records
    }

    /// 按记下时间分天（输入已经按时间倒序，和网页版一致）。同一条记录出现多次时只留第一次。
    public static func group(_ records: [RecordItem], now: Date = Date(), timeZone: TimeZone) -> [TimelineDay] {
        var days: [(key: String, date: Date, records: [RecordItem])] = []
        var seen = Set<String>()
        for record in records where seen.insert(record.id).inserted {
            let key = DisplayDate.dayKey(record.capturedAt, in: timeZone)
            if let last = days.indices.last, days[last].key == key {
                days[last].records.append(record)
            } else {
                days.append((key, record.capturedAt, [record]))
            }
        }
        return days.map {
            TimelineDay(
                key: $0.key,
                title: DisplayDate.dayHeader($0.date, now: now, in: timeZone),
                records: $0.records
            )
        }
    }
}
