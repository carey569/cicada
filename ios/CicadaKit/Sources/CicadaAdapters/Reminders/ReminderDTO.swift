import CicadaDomain
import Foundation

/// 一条提醒的响应（`ReminderOut`）。
public struct ReminderDTO: Decodable, Sendable {
    public let id: String
    public let title: String
    public let note: String?
    public let status: String
    public let timezone: String
    public let fireAt: Date
    public let rrule: String?
    public let recurrenceLabel: String?
    public let dueAt: Date?
    public let nextFireAt: Date?
    public let advance: [String]
    public let advanceLabel: String?
    public let nextNoticeAt: Date?
    public let snoozeUntil: Date?
    public let lastFiredAt: Date?
    public let source: String
    public let sourceRecordId: String?
    public let sourceMessageId: String?
    public let fireCount: Int

    /// 转成领域模型。
    public func toDomain() -> ReminderItem {
        ReminderItem(
            id: id,
            title: title,
            note: note,
            status: ReminderState(rawValue: status) ?? .active,
            timeZoneIdentifier: timezone,
            fireAt: fireAt,
            rrule: rrule,
            recurrenceLabel: recurrenceLabel,
            dueAt: dueAt,
            nextFireAt: nextFireAt,
            advance: advance,
            advanceLabel: advanceLabel,
            nextNoticeAt: nextNoticeAt,
            snoozeUntil: snoozeUntil,
            lastFiredAt: lastFiredAt,
            source: ReminderSource(rawValue: source) ?? .manual,
            sourceRecordId: sourceRecordId,
            sourceMessageId: sourceMessageId,
            fireCount: fireCount
        )
    }
}

/// 一次提醒触发的响应（`ReminderFireOut`）。
public struct ReminderFireDTO: Decodable, Sendable {
    public let id: String
    public let occurrenceAt: Date
    public let firedAt: Date?
    public let ackAction: String?

    /// 转成领域模型。
    public func toDomain() -> ReminderFireItem {
        ReminderFireItem(id: id, occurrenceAt: occurrenceAt, firedAt: firedAt, ackAction: ackAction)
    }
}

/// 提醒详情的响应（`ReminderDetailOut`：在 `ReminderOut` 上多了 `fires`）。
public struct ReminderDetailDTO: Decodable, Sendable {
    public let reminder: ReminderDTO
    public let fires: [ReminderFireDTO]

    private enum CodingKeys: String, CodingKey {
        case fires
    }

    public init(from decoder: any Decoder) throws {
        reminder = try ReminderDTO(from: decoder)
        let container = try decoder.container(keyedBy: CodingKeys.self)
        fires = try container.decode([ReminderFireDTO].self, forKey: .fires)
    }

    /// 转成领域模型。
    public func toDomain() -> ReminderDetail {
        ReminderDetail(reminder: reminder.toDomain(), fires: fires.map { $0.toDomain() })
    }
}

/// 提醒分页列表的响应（`Page[ReminderOut]`）。
public struct ReminderPageDTO: Decodable, Sendable {
    public let items: [ReminderDTO]
    public let total: Int

    /// 转成领域模型。
    public func toDomain() -> ReminderPage {
        ReminderPage(items: items.map { $0.toDomain() }, total: total)
    }
}

/// 新建提醒请求体（`CreateReminderIn`）。
struct CreateReminderBody: Encodable {
    let title: String
    let note: String?
    let fireAt: String
    let rrule: String?
    let timezone: String
    let advance: [String]

    init(_ input: CreateReminderInput) {
        let tz = TimeZone(identifier: input.timeZoneIdentifier) ?? .gmt
        title = input.title
        note = input.note
        fireAt = RFC3339.string(from: input.fireAt, timeZone: tz)
        rrule = input.rrule
        timezone = input.timeZoneIdentifier
        advance = input.advance
    }

    private enum CodingKeys: String, CodingKey {
        case title, note, fireAt, rrule, timezone, advance
    }

    func encode(to encoder: any Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(title, forKey: .title)
        if let note {
            try container.encode(note, forKey: .note)
        } else {
            try container.encodeNil(forKey: .note)
        }
        try container.encode(fireAt, forKey: .fireAt)
        if let rrule {
            try container.encode(rrule, forKey: .rrule)
        } else {
            try container.encodeNil(forKey: .rrule)
        }
        try container.encode(timezone, forKey: .timezone)
        try container.encode(advance, forKey: .advance)
    }
}

/// 修改提醒请求体（`UpdateReminderIn`）：没改的字段完全不编码，显式清空的编码为 `null`。
struct UpdateReminderBody: Encodable {
    let patch: UpdateReminderPatch
    let timeZone: TimeZone

    private enum CodingKeys: String, CodingKey {
        case title, note, fireAt, rrule, advance
    }

    func encode(to encoder: any Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        if let title = patch.title {
            try container.encode(title, forKey: .title)
        }
        switch patch.note {
        case .unchanged:
            break
        case .set(let note):
            try container.encode(note, forKey: .note)
        case .clear:
            try container.encodeNil(forKey: .note)
        }
        if let fireAt = patch.fireAt {
            try container.encode(RFC3339.string(from: fireAt, timeZone: timeZone), forKey: .fireAt)
        }
        switch patch.rrule {
        case .unchanged:
            break
        case .set(let rrule):
            try container.encode(rrule, forKey: .rrule)
        case .clear:
            try container.encodeNil(forKey: .rrule)
        }
        if let advance = patch.advance {
            try container.encode(advance, forKey: .advance)
        }
    }
}

/// 推迟提醒请求体（`SnoozeReminderIn`）。
struct SnoozeReminderBody: Encodable {
    let option: String
    let until: Date?

    init(_ choice: SnoozeChoice) {
        switch choice {
        case .preset(let preset):
            option = preset.rawValue
            until = nil
        case .custom(let date):
            option = "custom"
            until = date
        }
    }
}
