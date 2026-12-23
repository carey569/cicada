import Foundation

// 数据表与后端 borax、前端 lunar-data.ts 同源（农历 1900–2100 年），保证公历 → 农历换算三端完全一致。
// 不用系统 Calendar(.chinese)：部分年份（如 2027 年正月初一）系统日历与后端结果可能差一天。

/// 农历日期。
public struct LunarDate: Sendable, Equatable {
    /// 月份（1–12）。
    public let month: Int
    /// 是否闰月。
    public let isLeap: Bool
    /// 日期（1–30）。
    public let day: Int

    /// 创建。
    public init(month: Int, isLeap: Bool, day: Int) {
        self.month = month
        self.isLeap = isLeap
        self.day = day
    }

    /// RRULE 里的农历月份写法：闰四月写作 `4L`。
    public var rruleMonthCode: String {
        "\(month)\(isLeap ? "L" : "")"
    }

    /// 中文月份名，如「三月」「腊月」「闰六月」。
    public var monthName: String {
        LunarCalendar.monthName(month: month, isLeap: isLeap)
    }

    /// 中文日期名，如「初一」「二十」「廿九」。
    public var dayName: String {
        LunarCalendar.dayName(day)
    }
}

/// 公历 → 农历换算（1900–2100 年）。
public enum LunarCalendar {
    /// 数据表第一个农历年。
    public static let firstYear = 1900

    private static let daySeconds = 86_400
    private static let leapBigBit = 1 << 12
    private static let leapMonthShift = 13
    private static let leapMonthMask = 0xF
    private static let monthNames = [
        "正月", "二月", "三月", "四月", "五月", "六月",
        "七月", "八月", "九月", "十月", "十一月", "腊月",
    ]
    private static let digits = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十"]

    /// 农历 1900–2100 年每年编码：第 0–11 位为 1–12 月是否大月（30 天），第 12 位为闰月是否大月，第 13–16 位为闰几月。
    private static let years: [Int] = [
        0x10bd2, 0x00752, 0x00ea5, 0x0ab2a, 0x0064b, 0x00a9b, 0x09aa6, 0x0056a, 0x00b59, 0x04baa, 0x00752,
        0x0cda5, 0x00b25, 0x00a4b, 0x0ba4b, 0x002ad, 0x0056b, 0x045b5, 0x00da9, 0x0fe92, 0x00e92, 0x00d25,
        0x0ad2d, 0x00a56, 0x002b6, 0x09ad5, 0x006d4, 0x00ea9, 0x04f4a, 0x00e92, 0x0c6a6, 0x0052b, 0x00a57,
        0x0b956, 0x00b5a, 0x006d4, 0x07761, 0x00749, 0x0fb13, 0x00a93, 0x0052b, 0x0d51b, 0x00aad, 0x0056a,
        0x09da5, 0x00ba4, 0x00b49, 0x04d4b, 0x00a95, 0x0eaad, 0x00536, 0x00aad, 0x0baca, 0x005b2, 0x00da5,
        0x07ea2, 0x00d4a, 0x10595, 0x00a97, 0x00556, 0x0c575, 0x00ad5, 0x006d2, 0x08755, 0x00ea5, 0x0064a,
        0x0664f, 0x00a9b, 0x0eada, 0x0056a, 0x00b69, 0x0abb2, 0x00b52, 0x00b25, 0x08b2b, 0x00a4b, 0x10aab,
        0x002ad, 0x0056d, 0x0d5a9, 0x00da9, 0x00d92, 0x08e95, 0x00d25, 0x14e4d, 0x00a56, 0x002b6, 0x0c2f5,
        0x006d5, 0x00ea9, 0x0af52, 0x00e92, 0x00d26, 0x0652e, 0x00a57, 0x10ad6, 0x0035a, 0x006d5, 0x0ab69,
        0x00749, 0x00693, 0x08a9b, 0x0052b, 0x00a5b, 0x04aae, 0x0056a, 0x0edd5, 0x00ba4, 0x00b49, 0x0ad53,
        0x00a95, 0x0052d, 0x0855d, 0x00ab5, 0x12baa, 0x005d2, 0x00da5, 0x0de8a, 0x00d4a, 0x00c95, 0x08a9e,
        0x00556, 0x00ab5, 0x04ada, 0x006d2, 0x0c765, 0x00725, 0x0064b, 0x0a657, 0x00cab, 0x0055a, 0x0656e,
        0x00b69, 0x16f52, 0x00b52, 0x00b25, 0x0dd0b, 0x00a4b, 0x004ab, 0x0a2bb, 0x005ad, 0x00b6a, 0x04daa,
        0x00d92, 0x0eea5, 0x00d25, 0x00a55, 0x0ba4d, 0x004b6, 0x005b5, 0x076d2, 0x00ec9, 0x10f92, 0x00e92,
        0x00d26, 0x0d516, 0x00a57, 0x004d6, 0x09365, 0x00755, 0x00749, 0x0674b, 0x00693, 0x0eaab, 0x0052b,
        0x00a5b, 0x0aaba, 0x0056a, 0x00b65, 0x08baa, 0x00b4a, 0x10d95, 0x00a95, 0x0052d, 0x0c56d, 0x00ab5,
        0x005aa, 0x085d5, 0x00da5, 0x00d4a, 0x06e4d, 0x00c96, 0x0ecce, 0x00556, 0x00ab5, 0x0bad2, 0x006d2,
        0x00ea5, 0x0872a, 0x0064b, 0x10697, 0x004ab, 0x0055b, 0x0d556, 0x00b6a, 0x00752, 0x08b95, 0x00b25,
        0x00a8b, 0x04a4f, 0x004ab,
    ]

    /// 某时刻在指定时区对应的农历日期；超出 1900–2100 年范围返回 nil。
    public static func lunarDate(for date: Date, in timeZone: TimeZone) -> LunarDate? {
        let parts = DisplayDate.calendar(in: timeZone).dateComponents([.year, .month, .day], from: date)
        guard let year = parts.year, let month = parts.month, let day = parts.day else { return nil }
        return toLunar(year: year, month: month, day: day)
    }

    /// 公历年月日（月 1–12）→ 农历；超出范围或非法日期返回 nil。
    public static func toLunar(year: Int, month: Int, day: Int) -> LunarDate? {
        var utc = Calendar(identifier: .gregorian)
        utc.timeZone = .gmt
        guard let first = utc.date(from: DateComponents(year: 1900, month: 1, day: 31)),
            let target = utc.date(from: DateComponents(year: year, month: month, day: day))
        else { return nil }
        let check = utc.dateComponents([.year, .month, .day], from: target)
        guard check.year == year, check.month == month, check.day == day else { return nil }

        var offset = Int((target.timeIntervalSince(first) / Double(daySeconds)).rounded())
        guard offset >= 0 else { return nil }
        for info in years {
            let leapMonth = (info >> leapMonthShift) & leapMonthMask
            for lunarMonth in 1...12 {
                let normalDays = (info & (1 << (lunarMonth - 1))) != 0 ? 30 : 29
                if offset < normalDays {
                    return LunarDate(month: lunarMonth, isLeap: false, day: offset + 1)
                }
                offset -= normalDays
                if lunarMonth == leapMonth {
                    let leapDays = (info & leapBigBit) != 0 ? 30 : 29
                    if offset < leapDays {
                        return LunarDate(month: lunarMonth, isLeap: true, day: offset + 1)
                    }
                    offset -= leapDays
                }
            }
        }
        return nil
    }

    /// 月份中文名：3 →「三月」、12 →「腊月」、闰 6 →「闰六月」。
    public static func monthName(month: Int, isLeap: Bool) -> String {
        guard (1...monthNames.count).contains(month) else { return "" }
        return "\(isLeap ? "闰" : "")\(monthNames[month - 1])"
    }

    /// 日期中文名：1 →「初一」、20 →「二十」、29 →「廿九」。
    public static func dayName(_ day: Int) -> String {
        guard (1...30).contains(day) else { return "" }
        if day <= 10 { return "初\(digits[day - 1])" }
        if day < 20 { return "十\(digits[day - 11])" }
        if day == 20 { return "二十" }
        if day < 30 { return "廿\(digits[day - 21])" }
        return "三十"
    }
}
