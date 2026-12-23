import Foundation

/// 一条待排入 iOS 本地通知中心的提醒通知计划。
public struct PlannedReminderNotification: Sendable, Equatable, Identifiable {
    /// 通知类型：正式提醒或提前提醒。
    public enum Kind: String, Sendable, Equatable {
        /// 正式到点提醒（带「完成」「推迟」动作按钮）。
        case fire
        /// 提前提醒（不带动作按钮）。
        case advance
    }

    /// 本地通知标识符（如 `reminder.42.fire`、`reminder.42.notice`）。
    public let identifier: String
    /// 对应的提醒 ID。
    public let reminderId: String
    /// 类型。
    public let kind: Kind
    /// 触发时刻。
    public let fireDate: Date
    /// 通知标题。
    public let title: String
    /// 通知正文。
    public let body: String

    public var id: String { identifier }

    /// 创建。
    public init(
        identifier: String,
        reminderId: String,
        kind: Kind,
        fireDate: Date,
        title: String,
        body: String
    ) {
        self.identifier = identifier
        self.reminderId = reminderId
        self.kind = kind
        self.fireDate = fireDate
        self.title = title
        self.body = body
    }
}

/// 提醒本地通知的排程规划与文案生成（与后端 `reminders/domain/notice.py` 保持一致）。
public enum ReminderNotificationPlanner {
    /// 本地通知标识符的统一前缀（不触碰签名到期通知 `signing.expiry`）。
    public static let identifierPrefix = "reminder."
    /// 测试通知的标识符。
    public static let testIdentifier = "reminder.test"
    /// 最多排多少条提醒通知（iOS 每应用上限 64 条，留出签名到期与测试通知余量）。
    public static let defaultLimit = 56

    private static let titleMaxChars = 60
    private static let bodyMaxChars = 200
    private static let separator = " · "

    /// 判断某个通知标识符是否属于提醒排程（不含测试通知和签名到期通知）。
    public static func isScheduledReminderIdentifier(_ identifier: String) -> Bool {
        identifier.hasPrefix(identifierPrefix) && identifier != testIdentifier
    }

    /// 从 `upcoming` 和 `recurring` 列表算出接下来最早要响的本地通知（按触发时间从早到晚）。
    public static func plan(
        upcoming: [ReminderItem],
        recurring: [ReminderItem],
        now: Date = Date(),
        limit: Int = defaultLimit,
        fallbackTimeZone: TimeZone = .gmt
    ) -> [PlannedReminderNotification] {
        guard limit > 0 else { return [] }
        var seen = Set<String>()
        var candidates: [PlannedReminderNotification] = []

        for reminder in upcoming + recurring {
            guard seen.insert(reminder.id).inserted, reminder.status == .active else { continue }
            let tz = reminder.resolvedTimeZone(fallback: fallbackTimeZone)
            let recurrence = reminder.recurrenceText(fallbackTimeZone: tz)

            if let fireDate = reminder.nextFireAt, fireDate > now {
                let text = fireNoticeText(for: reminder, fireDate: fireDate, recurrence: recurrence, in: tz)
                candidates.append(
                    PlannedReminderNotification(
                        identifier: "\(identifierPrefix)\(reminder.id).fire",
                        reminderId: reminder.id,
                        kind: .fire,
                        fireDate: fireDate,
                        title: text.title,
                        body: text.body
                    )
                )
            }

            if let noticeDate = reminder.nextNoticeAt, noticeDate > now {
                let anchor = reminder.dueAt ?? reminder.nextFireAt ?? reminder.fireAt
                let text = advanceNoticeText(
                    for: reminder,
                    noticeDate: noticeDate,
                    occurrenceDate: anchor,
                    recurrence: recurrence,
                    in: tz
                )
                candidates.append(
                    PlannedReminderNotification(
                        identifier: "\(identifierPrefix)\(reminder.id).notice",
                        reminderId: reminder.id,
                        kind: .advance,
                        fireDate: noticeDate,
                        title: text.title,
                        body: text.body
                    )
                )
            }
        }

        candidates.sort { lhs, rhs in
            if lhs.fireDate != rhs.fireDate { return lhs.fireDate < rhs.fireDate }
            return lhs.identifier < rhs.identifier
        }
        return Array(candidates.prefix(limit))
    }

    // MARK: - 文案

    private static func fireNoticeText(
        for reminder: ReminderItem,
        fireDate: Date,
        recurrence: String?,
        in timeZone: TimeZone
    ) -> (title: String, body: String) {
        var segments = [DisplayDate.time(fireDate, in: timeZone)]
        if let recurrence, !recurrence.isEmpty {
            segments.append(recurrence)
        }
        if let recordId = reminder.sourceRecordId {
            segments.append("来自记录 #\(recordId)")
        }
        return (
            title: truncate("提醒：\(reminder.title)", limit: titleMaxChars),
            body: truncate(segments.joined(separator: separator), limit: bodyMaxChars)
        )
    }

    private static func advanceNoticeText(
        for reminder: ReminderItem,
        noticeDate: Date,
        occurrenceDate: Date,
        recurrence: String?,
        in timeZone: TimeZone
    ) -> (title: String, body: String) {
        let leadMinutes = Int((occurrenceDate.timeIntervalSince(noticeDate) / 60.0).rounded())
        let title: String
        if leadMinutes > 0 {
            title = "还有 \(ReminderAdvance.describeMinutes(leadMinutes))：\(reminder.title)"
        } else {
            title = "提前提醒：\(reminder.title)"
        }
        let parts = DisplayDate.calendar(in: timeZone).dateComponents([.month, .day], from: occurrenceDate)
        let when =
            "\(parts.month ?? 1) 月 \(parts.day ?? 1) 日 \(DisplayDate.weekday(occurrenceDate, in: timeZone)) \(DisplayDate.time(occurrenceDate, in: timeZone))"
        var segments = [when]
        if let recurrence, !recurrence.isEmpty {
            segments.append(recurrence)
        }
        if let recordId = reminder.sourceRecordId {
            segments.append("来自记录 #\(recordId)")
        }
        return (
            title: truncate(title, limit: titleMaxChars),
            body: truncate(segments.joined(separator: separator), limit: bodyMaxChars)
        )
    }

    private static func truncate(_ text: String, limit: Int) -> String {
        guard text.count > limit, limit > 1 else { return text }
        return String(text.prefix(limit - 1)) + "…"
    }
}
