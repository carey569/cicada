import Foundation

/// PATCH 请求里一个可清空字段的变化：没改、改成新值、显式清空（JSON 编码为 `null`）。
public enum PatchField<Value: Sendable & Equatable>: Sendable, Equatable {
    /// 没动，不发这个字段。
    case unchanged
    /// 改成新值。
    case set(Value)
    /// 清空，发 `null`。
    case clear

    /// 由前后可选值算出变化。
    public static func between(old: Value?, new: Value?) -> Self {
        guard old != new else { return .unchanged }
        if let new { return .set(new) }
        return .clear
    }
}

/// 新建提醒的参数（`POST /api/v1/reminders`）。
public struct CreateReminderInput: Sendable, Equatable {
    /// 标题。
    public let title: String
    /// 备注；空字符串已转为 nil。
    public let note: String?
    /// 计划时间（重复提醒为第一次）。
    public let fireAt: Date
    /// 重复规则；单次提醒为 nil。
    public let rrule: String?
    /// 提醒时区名（IANA）。
    public let timeZoneIdentifier: String
    /// 提前提醒（ISO 8601 时长），从早到晚。
    public let advance: [String]

    /// 创建。
    public init(
        title: String,
        note: String?,
        fireAt: Date,
        rrule: String?,
        timeZoneIdentifier: String,
        advance: [String]
    ) {
        self.title = title
        self.note = note
        self.fireAt = fireAt
        self.rrule = rrule
        self.timeZoneIdentifier = timeZoneIdentifier
        self.advance = advance
    }
}

/// 修改提醒的差异参数（`PATCH /api/v1/reminders/{id}`）。只带变动的字段。
public struct UpdateReminderPatch: Sendable, Equatable {
    /// 新标题；nil 表示没改。
    public let title: String?
    /// 备注变化。
    public let note: PatchField<String>
    /// 新计划时间；时间或重复规则有变动时一并给出。
    public let fireAt: Date?
    /// 重复规则变化；时间或重复规则有变动时一并给出。
    public let rrule: PatchField<String>
    /// 新的提前提醒列表；nil 表示没改，空数组表示去掉提前提醒。
    public let advance: [String]?

    /// 创建。
    public init(
        title: String? = nil,
        note: PatchField<String> = .unchanged,
        fireAt: Date? = nil,
        rrule: PatchField<String> = .unchanged,
        advance: [String]? = nil
    ) {
        self.title = title
        self.note = note
        self.fireAt = fireAt
        self.rrule = rrule
        self.advance = advance
    }

    /// 没有任何改动。
    public var isEmpty: Bool {
        title == nil && note == .unchanged && fireAt == nil && rrule == .unchanged && advance == nil
    }
}

/// 表单本地校验错误。
public enum ReminderFormError: Error, Sendable, Equatable {
    /// 标题为空。
    case emptyTitle
    /// 标题超过 200 字。
    case titleTooLong
    /// 备注超过 2000 字。
    case noteTooLong
    /// 选了「自定义」重复规则但没填内容。
    case emptyCustomRrule
    /// 农历重复超出 1900–2100 年支持范围。
    case lunarOutOfRange

    /// 给用户看的提示。
    public var message: String {
        switch self {
        case .emptyTitle: "请填写标题"
        case .titleTooLong: "标题最多 \(ReminderFormState.titleMaxLength) 个字"
        case .noteTooLong: "备注最多 \(ReminderFormState.noteMaxLength) 个字"
        case .emptyCustomRrule: "请填写自定义重复规则"
        case .lunarOutOfRange: "农历重复只支持 1900–2100 年"
        }
    }
}

/// 新建 / 编辑提醒表单的值与转换规则（和网页版 `form-values.ts`、`useSaveReminder.ts` 一致）。
public struct ReminderFormState: Sendable, Equatable {
    /// 标题最大字数。
    public static let titleMaxLength = 200
    /// 备注最大字数。
    public static let noteMaxLength = 2000
    /// 自定义 RRULE 最大长度。
    public static let rruleMaxLength = 500

    /// 标题。
    public var title: String
    /// 备注。
    public var note: String
    /// 计划时间（精确到分）。
    public var fireAt: Date
    /// 重复选项。
    public var repeatOption: RepeatOption
    /// 自定义 RRULE 原文。
    public var customRrule: String
    /// 提前提醒（ISO 8601 时长）。
    public var advance: [String]

    /// 创建。
    public init(
        title: String,
        note: String,
        fireAt: Date,
        repeatOption: RepeatOption,
        customRrule: String,
        advance: [String]
    ) {
        self.title = title
        self.note = note
        self.fireAt = Self.truncatedToMinute(fireAt)
        self.repeatOption = repeatOption
        self.customRrule = customRrule
        self.advance = ReminderAdvance.sort(advance)
    }

    /// 新建提醒的初始值：下一个整点（和网页版 `emptyFormValues` 一致）。
    public static func empty(now: Date = Date()) -> Self {
        let hourSeconds = 3600.0
        let nextHour = Date(timeIntervalSince1970: (floor(now.timeIntervalSince1970 / hourSeconds) + 1) * hourSeconds)
        return Self(
            title: "",
            note: "",
            fireAt: nextHour,
            repeatOption: .none,
            customRrule: "",
            advance: []
        )
    }

    /// 编辑已有提醒时的初始值；时间取当前这一次的计划时间（`dueAt ?? fireAt`）。
    public static func from(_ reminder: ReminderItem, fallbackTimeZone: TimeZone = .gmt) -> Self {
        let anchor = Self.truncatedToMinute(reminder.dueAt ?? reminder.fireAt)
        let tz = reminder.resolvedTimeZone(fallback: fallbackTimeZone)
        let option = ReminderRecurrence.rruleToRepeat(reminder.rrule, date: anchor, in: tz)
        return Self(
            title: reminder.title,
            note: reminder.note ?? "",
            fireAt: anchor,
            repeatOption: option,
            customRrule: option == .custom ? ReminderRecurrence.normalize(reminder.rrule ?? "") : "",
            advance: reminder.advance
        )
    }

    /// 切换一个提前提醒预设（已选则取消，未选且未满 5 个则加入并按从早到晚排好）。
    public mutating func toggleAdvance(_ duration: String) {
        let normalized = duration.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        let current = ReminderAdvance.sort(advance)
        if current.contains(normalized) {
            advance = current.filter { $0 != normalized }
        } else if current.count < ReminderAdvance.maxCount {
            advance = ReminderAdvance.sort(current + [normalized])
        }
    }

    /// 校验并转成新建请求的参数。
    public func toCreateInput(in timeZone: TimeZone) throws -> CreateReminderInput {
        let resolved = try validate(in: timeZone)
        return CreateReminderInput(
            title: resolved.title,
            note: resolved.note,
            fireAt: resolved.fireAt,
            rrule: resolved.rrule,
            timeZoneIdentifier: timeZone.identifier,
            advance: resolved.advance
        )
    }

    /// 与编辑前的初始状态对比，生成只含变动字段的 `UpdateReminderPatch`（只改标题时不发 `fireAt`，避免清空推迟）。
    public func toUpdatePatch(comparedTo initial: ReminderFormState, in timeZone: TimeZone) throws
        -> UpdateReminderPatch
    {
        let next = try validate(in: timeZone)
        let previous = try initial.validate(in: timeZone)

        let title = next.title != previous.title ? next.title : nil
        let note = PatchField.between(old: previous.note, new: next.note)
        let timeOrRuleChanged = next.fireAt != previous.fireAt || next.rrule != previous.rrule
        let fireAt = timeOrRuleChanged ? next.fireAt : nil
        let rrule: PatchField<String>
        if timeOrRuleChanged {
            rrule = next.rrule.map(PatchField.set) ?? .clear
        } else {
            rrule = .unchanged
        }
        let advance = next.advance != previous.advance ? next.advance : nil
        return UpdateReminderPatch(title: title, note: note, fireAt: fireAt, rrule: rrule, advance: advance)
    }

    /// 去掉秒和小数秒（和 `<input type="datetime-local">` 精度一致）。
    public static func truncatedToMinute(_ date: Date) -> Date {
        Date(timeIntervalSince1970: floor(date.timeIntervalSince1970 / 60.0) * 60.0)
    }

    // MARK: - 内部

    private struct Validated {
        let title: String
        let note: String?
        let fireAt: Date
        let rrule: String?
        let advance: [String]
    }

    private func validate(in timeZone: TimeZone) throws -> Validated {
        let trimmedTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedTitle.isEmpty else { throw ReminderFormError.emptyTitle }
        guard trimmedTitle.count <= Self.titleMaxLength else { throw ReminderFormError.titleTooLong }

        let trimmedNote = note.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmedNote.count <= Self.noteMaxLength else { throw ReminderFormError.noteTooLong }

        let alignedFireAt = Self.truncatedToMinute(fireAt)
        if repeatOption.isLunar, LunarCalendar.lunarDate(for: alignedFireAt, in: timeZone) == nil {
            throw ReminderFormError.lunarOutOfRange
        }
        if repeatOption == .custom, ReminderRecurrence.normalize(customRrule).isEmpty {
            throw ReminderFormError.emptyCustomRrule
        }
        let rrule = ReminderRecurrence.repeatToRrule(
            repeatOption,
            date: alignedFireAt,
            in: timeZone,
            customRrule: customRrule
        )
        return Validated(
            title: trimmedTitle,
            note: trimmedNote.isEmpty ? nil : trimmedNote,
            fireAt: alignedFireAt,
            rrule: rrule,
            advance: Array(ReminderAdvance.sort(advance).prefix(ReminderAdvance.maxCount))
        )
    }
}
