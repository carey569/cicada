import Foundation

/// 提醒从哪里来。
public enum ReminderSource: String, Sendable {
    /// 对话里让助手创建的。
    case chat
    /// 记录加工时识别或采纳建议创建的。
    case capture
    /// 提醒页手动新建的。
    case manual
}

/// 提醒列表查询的分组（`GET /api/v1/reminders?group=…`）。
public enum ReminderGroup: String, Sendable, CaseIterable {
    /// 待处理和已错过。
    case attention
    /// 单次、还没到点。
    case upcoming
    /// 重复提醒。
    case recurring
    /// 已完成和已取消。
    case history
}

/// 推迟的预设选项。
public enum SnoozePreset: String, Sendable, CaseIterable {
    /// 10 分钟后。
    case tenMinutes = "10m"
    /// 1 小时后。
    case oneHour = "1h"
    /// 今晚 20:00。
    case tonight = "tonight"
    /// 明天 9:00。
    case tomorrowMorning = "tomorrow-morning"

    /// 界面上的名字（和网页版一致）。
    public var label: String {
        switch self {
        case .tenMinutes: "10 分钟后"
        case .oneHour: "1 小时后"
        case .tonight: "今晚 20:00"
        case .tomorrowMorning: "明天 9:00"
        }
    }
}

/// 推迟方式：预设或指定时刻。
public enum SnoozeChoice: Sendable, Equatable {
    /// 预设选项。
    case preset(SnoozePreset)
    /// 自定义推迟到的时间。
    case custom(until: Date)

    /// 检查自定义推迟时间；太近或已过去时返回错误提示（和网页版 30 秒缓冲一致）。
    public static func validationMessage(forCustom until: Date, now: Date = Date()) -> String? {
        until.timeIntervalSince(now) <= 30 ? "这个时间已经过了" : nil
    }
}

extension ReminderState {
    /// 详情页上的状态说明（和网页版一致）。
    public var statusLabel: String {
        switch self {
        case .active: "等待中"
        case .fired: "已提醒，待处理"
        case .missed: "已错过"
        case .done: "已完成"
        case .cancelled: "已取消"
        }
    }

    /// 还没结束（可完成、可编辑、可删除）。
    public var isOpen: Bool {
        switch self {
        case .active, .fired, .missed: true
        case .done, .cancelled: false
        }
    }

    /// 已完成或已取消。
    public var isEnded: Bool { !isOpen }
}

/// 一条提醒。
public struct ReminderItem: Sendable, Equatable, Identifiable {
    private static let daySeconds: TimeInterval = 86_400

    /// 提醒 ID。
    public let id: String
    /// 标题。
    public let title: String
    /// 备注。
    public let note: String?
    /// 当前状态。
    public let status: ReminderState
    /// 提醒自己的 IANA 时区名（如 `Asia/Shanghai`）。
    public let timeZoneIdentifier: String
    /// 单次提醒的计划时间；重复提醒是第一次的时间（DTSTART）。
    public let fireAt: Date
    /// RFC 5545 重复规则；单次提醒为 nil。
    public let rrule: String?
    /// 后端生成的重复规则中文描述，如「每周一 09:30」。
    public let recurrenceLabel: String?
    /// 当前这一次的计划时间。
    public let dueAt: Date?
    /// 下一次正式提醒时间（含推迟，不含提前提醒）；只在 active 时有值。
    public let nextFireAt: Date?
    /// 提前提醒（ISO 8601 时长，如 `P30D`），从早到晚。
    public let advance: [String]
    /// 后端生成的提前提醒中文描述，如「提前 30 天、1 周」。
    public let advanceLabel: String?
    /// 下一次提前提醒时间。
    public let nextNoticeAt: Date?
    /// 推迟到的时间。
    public let snoozeUntil: Date?
    /// 最近一次触发时间。
    public let lastFiredAt: Date?
    /// 来源。
    public let source: ReminderSource
    /// 关联的记录 ID。
    public let sourceRecordId: String?
    /// 关联的对话消息 ID。
    public let sourceMessageId: String?
    /// 累计触发次数。
    public let fireCount: Int

    /// 创建。
    public init(
        id: String,
        title: String,
        note: String?,
        status: ReminderState,
        timeZoneIdentifier: String,
        fireAt: Date,
        rrule: String?,
        recurrenceLabel: String?,
        dueAt: Date?,
        nextFireAt: Date?,
        advance: [String],
        advanceLabel: String?,
        nextNoticeAt: Date?,
        snoozeUntil: Date?,
        lastFiredAt: Date?,
        source: ReminderSource,
        sourceRecordId: String?,
        sourceMessageId: String?,
        fireCount: Int
    ) {
        self.id = id
        self.title = title
        self.note = note
        self.status = status
        self.timeZoneIdentifier = timeZoneIdentifier
        self.fireAt = fireAt
        self.rrule = rrule
        self.recurrenceLabel = recurrenceLabel
        self.dueAt = dueAt
        self.nextFireAt = nextFireAt
        self.advance = advance
        self.advanceLabel = advanceLabel
        self.nextNoticeAt = nextNoticeAt
        self.snoozeUntil = snoozeUntil
        self.lastFiredAt = lastFiredAt
        self.source = source
        self.sourceRecordId = sourceRecordId
        self.sourceMessageId = sourceMessageId
        self.fireCount = fireCount
    }

    /// 还没结束。
    public var isOpen: Bool { status.isOpen }

    /// 已结束（已完成或已取消）。
    public var isEnded: Bool { status.isEnded }

    /// 列表和详情里显示的时间：等待中的显示下一次，已推送的显示计划时间（和网页版 `displayTime` 一致）。
    public var displayTime: Date { nextFireAt ?? dueAt ?? fireAt }

    /// 提醒自己的时区；标识符不认识时回退到 `fallback`。
    public func resolvedTimeZone(fallback: TimeZone = .gmt) -> TimeZone {
        TimeZone(identifier: timeZoneIdentifier) ?? fallback
    }

    /// 当前能否推迟：单次提醒在已推送或已错过时可推迟；重复提醒需在最近 24 小时内触发过（和网页版一致）。
    public func canSnooze(now: Date = Date()) -> Bool {
        if rrule == nil {
            return status == .fired || status == .missed
        }
        guard status == .active, let lastFiredAt else { return false }
        return now.timeIntervalSince(lastFiredAt) < Self.daySeconds
    }

    /// 重复规则的中文说明；单次提醒返回 nil。
    public func recurrenceText(fallbackTimeZone: TimeZone = .gmt) -> String? {
        guard let rrule else { return nil }
        if let recurrenceLabel, !recurrenceLabel.isEmpty { return recurrenceLabel }
        return ReminderRecurrence.describeRrule(rrule, date: fireAt, in: resolvedTimeZone(fallback: fallbackTimeZone))
    }

    /// 列表行左侧的 SF Symbol 图标名。
    public var symbolName: String {
        switch status {
        case .fired: return "bell.badge"
        case .missed: return "exclamationmark.triangle"
        case .active, .done, .cancelled:
            return rrule != nil ? "repeat" : "clock"
        }
    }

    /// 列表行副标题（和网页版 `ReminderRow` 一致）。
    public func rowSubtitle(now: Date = Date(), fallbackTimeZone: TimeZone = .gmt) -> String {
        let tz = resolvedTimeZone(fallback: fallbackTimeZone)
        var text = ""
        if let recurrence = recurrenceText(fallbackTimeZone: tz) {
            text += "\(recurrence) · 下次 "
        }
        text += DisplayDate.shortDateTime(displayTime, now: now, in: tz)
        if !isEnded, let advanceLabel, !advanceLabel.isEmpty {
            text += " · \(advanceLabel)"
        }
        if status == .cancelled {
            text += " · 已取消"
        }
        return text
    }

    /// 来源的文字说明（关联记录由界面做成可点击跳转）。
    public var sourceLabel: String {
        if let sourceRecordId {
            return "来自记录 #\(sourceRecordId)"
        }
        switch source {
        case .chat: return "来自对话"
        case .capture, .manual: return "手动创建"
        }
    }
}

/// 一次提醒触发记录。
public struct ReminderFireItem: Sendable, Equatable, Identifiable {
    /// 触发记录 ID。
    public let id: String
    /// 计划时间。
    public let occurrenceAt: Date
    /// 实际触发时间。
    public let firedAt: Date?
    /// 用户确认动作（`complete` / `snooze`）。
    public let ackAction: String?

    /// 创建。
    public init(id: String, occurrenceAt: Date, firedAt: Date?, ackAction: String?) {
        self.id = id
        self.occurrenceAt = occurrenceAt
        self.firedAt = firedAt
        self.ackAction = ackAction
    }
}

/// 提醒详情（含最近 10 次触发记录）。
public struct ReminderDetail: Sendable, Equatable {
    /// 提醒本体。
    public let reminder: ReminderItem
    /// 最近触发记录，新的在前。
    public let fires: [ReminderFireItem]

    /// 创建。
    public init(reminder: ReminderItem, fires: [ReminderFireItem]) {
        self.reminder = reminder
        self.fires = fires
    }
}

/// 提醒列表的一页。
public struct ReminderPage: Sendable, Equatable {
    /// 提醒列表。
    public let items: [ReminderItem]
    /// 总条数。
    public let total: Int

    /// 创建。
    public init(items: [ReminderItem], total: Int) {
        self.items = items
        self.total = total
    }
}

/// 提醒页的五个分组（待处理 → 已错过 → 即将到来 → 重复 → 已完成）。
public struct ReminderSections: Sendable, Equatable {
    /// 已推送、等待处理。
    public let fired: [ReminderItem]
    /// 停机期间错过的。
    public let missed: [ReminderItem]
    /// 单次、还没到点。
    public let upcoming: [ReminderItem]
    /// 重复提醒。
    public let recurring: [ReminderItem]
    /// 已完成 / 已取消（最近一页）。
    public let history: [ReminderItem]
    /// 已完成 / 已取消总条数。
    public let historyTotal: Int

    /// 创建。
    public init(
        fired: [ReminderItem],
        missed: [ReminderItem],
        upcoming: [ReminderItem],
        recurring: [ReminderItem],
        history: [ReminderItem],
        historyTotal: Int
    ) {
        self.fired = fired
        self.missed = missed
        self.upcoming = upcoming
        self.recurring = recurring
        self.history = history
        self.historyTotal = historyTotal
    }

    /// 由四组接口响应组装（和网页版 `useReminderList` 一致）。
    public init(
        attention: ReminderPage,
        upcoming: ReminderPage,
        recurring: ReminderPage,
        history: ReminderPage
    ) {
        self.init(
            fired: attention.items.filter { $0.status != .missed },
            missed: attention.items.filter { $0.status == .missed },
            upcoming: upcoming.items,
            recurring: recurring.items,
            history: history.items,
            historyTotal: history.total
        )
    }

    /// 没有任何提醒。
    public var isEmpty: Bool {
        fired.isEmpty && missed.isEmpty && upcoming.isEmpty && recurring.isEmpty && historyTotal == 0
    }
}
