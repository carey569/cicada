import Foundation

/// 提醒的「重复」选项（与网页版 `RepeatOption` 一致）。
public enum RepeatOption: String, Sendable, CaseIterable {
    /// 不重复。
    case none
    /// 每天。
    case daily
    /// 工作日（周一至周五）。
    case weekdays
    /// 每周。
    case weekly
    /// 每月（公历）。
    case monthly
    /// 每年（公历）。
    case yearly
    /// 每月（农历）。
    case lunarMonthly
    /// 每年（农历）。
    case lunarYearly
    /// 自定义 RRULE。
    case custom

    /// 是否农历重复。
    public var isLunar: Bool {
        self == .lunarMonthly || self == .lunarYearly
    }
}

/// 重复规则（RRULE）与界面「重复」选项的互转及中文描述（和网页版 `rrule-options.ts` 一致）。
public enum ReminderRecurrence {
    private static let weekdayCodes = ["SU", "MO", "TU", "WE", "TH", "FR", "SA"]
    private static let weekdayLabels = ["日", "一", "二", "三", "四", "五", "六"]
    private static let workdays = "FR,MO,TH,TU,WE"
    private static let lunarScale = "CHINESE"
    private static let ignoredKeys: Set<String> = ["WKST"]
    private static let defaultValues: [String: String] = [
        "INTERVAL": "1",
        "SKIP": "BACKWARD",
        "BYSECOND": "0",
    ]

    /// 去掉首尾空白与开头的 `RRULE:` 前缀。
    public static func normalize(_ rrule: String) -> String {
        let trimmed = rrule.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.lowercased().hasPrefix("rrule:") {
            return String(trimmed.dropFirst(6)).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return trimmed
    }

    /// RRULE → 「重复」选项。
    public static func rruleToRepeat(_ rrule: String?, date: Date, in timeZone: TimeZone) -> RepeatOption {
        guard let rrule else { return .none }
        let normalized = normalize(rrule)
        guard !normalized.isEmpty else { return .none }
        var parts = parse(normalized)
        let components = zonedParts(for: date, in: timeZone)
        dropSameClock(&parts, hour: components.hour, minute: components.minute)

        if let rscale = parts["RSCALE"] {
            guard rscale == lunarScale else { return .custom }
            return lunarRuleToRepeat(parts, lunar: LunarCalendar.lunarDate(for: date, in: timeZone))
        }

        let freq = parts["FREQ"]
        if freq == "DAILY", onlyKeys(parts, ["FREQ"]) {
            return .daily
        }
        if freq == "WEEKLY", onlyKeys(parts, ["FREQ", "BYDAY"]) {
            let days = (parts["BYDAY"] ?? "").split(separator: ",").map(String.init).sorted().joined(separator: ",")
            if days == workdays { return .weekdays }
            if days == weekdayCodes[components.weekday] { return .weekly }
        }
        if freq == "MONTHLY", onlyKeys(parts, ["FREQ", "BYMONTHDAY"]),
            parts["BYMONTHDAY"] == String(components.day)
        {
            return .monthly
        }
        if freq == "YEARLY" {
            if onlyKeys(parts, ["FREQ"]) { return .yearly }
            if onlyKeys(parts, ["FREQ", "BYMONTH", "BYMONTHDAY"]),
                parts["BYMONTH"] == String(components.month),
                parts["BYMONTHDAY"] == String(components.day)
            {
                return .yearly
            }
        }
        return .custom
    }

    /// 「重复」选项 → RRULE；不重复或农历超出范围时返回 nil。
    public static func repeatToRrule(
        _ option: RepeatOption,
        date: Date,
        in timeZone: TimeZone,
        customRrule: String = ""
    ) -> String? {
        let components = zonedParts(for: date, in: timeZone)
        switch option {
        case .none:
            return nil
        case .daily:
            return "FREQ=DAILY"
        case .weekdays:
            return "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
        case .weekly:
            return "FREQ=WEEKLY;BYDAY=\(weekdayCodes[components.weekday])"
        case .monthly:
            return "FREQ=MONTHLY;BYMONTHDAY=\(components.day)"
        case .yearly:
            return "FREQ=YEARLY;BYMONTH=\(components.month);BYMONTHDAY=\(components.day)"
        case .lunarMonthly:
            guard let lunar = LunarCalendar.lunarDate(for: date, in: timeZone) else { return nil }
            return "FREQ=MONTHLY;RSCALE=\(lunarScale);BYMONTHDAY=\(lunar.day)"
        case .lunarYearly:
            guard let lunar = LunarCalendar.lunarDate(for: date, in: timeZone) else { return nil }
            return "FREQ=YEARLY;RSCALE=\(lunarScale);BYMONTH=\(lunar.rruleMonthCode);BYMONTHDAY=\(lunar.day)"
        case .custom:
            let value = normalize(customRrule)
            return value.isEmpty ? nil : value
        }
    }

    /// 「重复」选项的中文描述（在选择器里跟当前选定的日期联动）。
    public static func describeRepeat(_ option: RepeatOption, date: Date?, in timeZone: TimeZone) -> String {
        let components = date.map { zonedParts(for: $0, in: timeZone) }
        let lunar = date.flatMap { LunarCalendar.lunarDate(for: $0, in: timeZone) }
        switch option {
        case .none:
            return "不重复"
        case .daily:
            return "每天"
        case .weekdays:
            return "工作日"
        case .weekly:
            guard let components else { return "每周" }
            return "每周\(weekdayLabels[components.weekday])"
        case .monthly:
            guard let components else { return "每月" }
            return "每月 \(components.day) 日"
        case .yearly:
            guard let components else { return "每年" }
            return "每年 \(components.month) 月 \(components.day) 日"
        case .lunarMonthly:
            guard let lunar else { return "每月（农历）" }
            return "每月农历\(lunar.dayName)"
        case .lunarYearly:
            guard let lunar else { return "每年（农历）" }
            return "每年农历\(lunar.monthName)\(lunar.dayName)"
        case .custom:
            return "自定义"
        }
    }

    /// RRULE 的中文描述；无法归入预设的显示「自定义（<规则>）」。
    public static func describeRrule(_ rrule: String, date: Date, in timeZone: TimeZone) -> String {
        let option = rruleToRepeat(rrule, date: date, in: timeZone)
        if option == .custom {
            return "自定义（\(normalize(rrule))）"
        }
        return describeRepeat(option, date: date, in: timeZone)
    }

    // MARK: - 内部

    private struct ZonedParts {
        let month: Int
        let day: Int
        /// 0 = 周日 … 6 = 周六
        let weekday: Int
        let hour: Int
        let minute: Int
    }

    private static func zonedParts(for date: Date, in timeZone: TimeZone) -> ZonedParts {
        let calendar = DisplayDate.calendar(in: timeZone)
        let raw = calendar.dateComponents([.month, .day, .weekday, .hour, .minute], from: date)
        let weekday = max(((raw.weekday ?? 1) - 1) % 7, 0)
        return ZonedParts(
            month: raw.month ?? 1,
            day: raw.day ?? 1,
            weekday: weekday,
            hour: raw.hour ?? 0,
            minute: raw.minute ?? 0
        )
    }

    private static func parse(_ rrule: String) -> [String: String] {
        var parts: [String: String] = [:]
        for segment in normalize(rrule).split(separator: ";") {
            let pair = segment.split(separator: "=", maxSplits: 1)
            guard pair.count == 2 else { continue }
            let name = pair[0].trimmingCharacters(in: .whitespaces).uppercased()
            let value = pair[1].trimmingCharacters(in: .whitespaces).uppercased()
            guard !name.isEmpty, !value.isEmpty else { continue }
            if ignoredKeys.contains(name) || defaultValues[name] == value { continue }
            parts[name] = value
        }
        return parts
    }

    /// 写死的钟点（如 `BYHOUR=8;BYMINUTE=0`）和提醒时间的钟点相同时不影响含义，去掉后再判断。
    private static func dropSameClock(_ parts: inout [String: String], hour: Int, minute: Int) {
        if let rawHour = parts["BYHOUR"], let given = Int(rawHour), given == hour {
            parts.removeValue(forKey: "BYHOUR")
        }
        if let rawMinute = parts["BYMINUTE"], let given = Int(rawMinute), given == minute {
            parts.removeValue(forKey: "BYMINUTE")
        }
    }

    private static func onlyKeys(_ parts: [String: String], _ keys: [String]) -> Bool {
        parts.count == keys.count && keys.allSatisfy { parts[$0] != nil }
    }

    private static func lunarRuleToRepeat(_ parts: [String: String], lunar: LunarDate?) -> RepeatOption {
        guard let lunar, parts["BYMONTHDAY"] == String(lunar.day) else { return .custom }
        let freq = parts["FREQ"]
        if freq == "MONTHLY", onlyKeys(parts, ["FREQ", "RSCALE", "BYMONTHDAY"]) {
            return .lunarMonthly
        }
        if freq == "YEARLY", onlyKeys(parts, ["FREQ", "RSCALE", "BYMONTH", "BYMONTHDAY"]),
            parts["BYMONTH"] == lunar.rruleMonthCode
        {
            return .lunarYearly
        }
        return .custom
    }
}

/// 提前提醒（ISO 8601 时长，如 `P30D`、`P7D`、`PT2H`）的解析、排序与描述（和网页版 `advance-options.ts` 一致）。
public enum ReminderAdvance {
    /// 表单里列出的常用提前量。
    public static let presets = ["P30D", "P7D", "P3D", "P1D", "PT2H", "PT30M"]
    /// 最多可选个数。
    public static let maxCount = 5

    private static let dayMinutes = 24 * 60

    /// 时长 → 总分钟数；格式不对（如含年/月 `P1M`）或为 0 时返回 nil。
    public static func durationMinutes(_ value: String) -> Int? {
        let text = value.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        guard text.hasPrefix("P"), text.count > 1 else { return nil }
        var index = text.index(after: text.startIndex)
        var weeks = 0
        var days = 0
        var hours = 0
        var minutes = 0
        var inTime = false
        var hasComponent = false
        var sawWeeks = false
        var sawDays = false
        var sawHours = false
        var sawMinutes = false

        while index < text.endIndex {
            if text[index] == "T" {
                guard !inTime else { return nil }
                inTime = true
                index = text.index(after: index)
                guard index < text.endIndex else { return nil }
                continue
            }
            let numStart = index
            while index < text.endIndex, text[index].isASCII, text[index].isNumber {
                index = text.index(after: index)
            }
            guard numStart < index, index < text.endIndex, let number = Int(text[numStart..<index]) else {
                return nil
            }
            let unit = text[index]
            index = text.index(after: index)
            hasComponent = true
            switch (inTime, unit) {
            case (false, "W") where !sawWeeks && !sawDays:
                weeks = number
                sawWeeks = true
            case (false, "D") where !sawDays:
                days = number
                sawDays = true
            case (true, "H") where !sawHours && !sawMinutes:
                hours = number
                sawHours = true
            case (true, "M") where !sawMinutes:
                minutes = number
                sawMinutes = true
            default:
                return nil
            }
        }
        guard hasComponent else { return nil }
        let total = (weeks * 7 + days) * dayMinutes + hours * 60 + minutes
        return total > 0 ? total : nil
    }

    /// 时长的中文描述：「30 天」「1 周」「2 小时」「1 天 12 小时」；认不出时原样返回。
    public static func describeDuration(_ value: String) -> String {
        guard let total = durationMinutes(value) else { return value }
        return describeMinutes(total)
    }

    /// 分钟数 → 中文描述（和后端 `advance_label` 规则一致：不超过 4 周的整周写「N 周」）。
    public static func describeMinutes(_ total: Int) -> String {
        guard total > 0 else { return "0 分钟" }
        let days = total / dayMinutes
        let rest = total % dayMinutes
        if days > 0, rest == 0, days % 7 == 0, days <= 28 {
            return "\(days / 7) 周"
        }
        var parts: [String] = []
        if days > 0 { parts.append("\(days) 天") }
        if rest / 60 > 0 { parts.append("\(rest / 60) 小时") }
        if rest % 60 > 0 { parts.append("\(rest % 60) 分钟") }
        return parts.joined(separator: " ")
    }

    /// 从早到晚（提前得多的在前）排列，去掉重复（如 `P7D` 与 `P1W`）和认不出的项。
    public static func sort(_ values: [String]) -> [String] {
        var seen: [Int: String] = [:]
        for raw in values {
            guard let minutes = durationMinutes(raw), seen[minutes] == nil else { continue }
            seen[minutes] = raw.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        }
        return seen.sorted { $0.key > $1.key }.map(\.value)
    }
}
