import CicadaDomain
import Foundation
import Testing

private let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .gmt
private let newYork = TimeZone(identifier: "America/New_York") ?? .gmt

/// 上海时间的某一刻。
private func at(_ year: Int, _ month: Int, _ day: Int, _ hour: Int = 0, _ minute: Int = 0, in zone: TimeZone = shanghai)
    -> Date
{
    let components = DateComponents(
        calendar: DisplayDate.calendar(in: zone), timeZone: zone, year: year, month: month, day: day, hour: hour,
        minute: minute)
    return components.date ?? Date(timeIntervalSince1970: 0)
}

@Suite("中文日期写法")
struct DisplayDateTests {
    // 2026-12-14 是周一。
    private let now = at(2026, 12, 14, 10, 30)

    @Test("按天分组的标题")
    func dayHeader() {
        #expect(DisplayDate.dayHeader(at(2026, 12, 14, 0, 1), now: now, in: shanghai) == "今天")
        #expect(DisplayDate.dayHeader(at(2026, 12, 13, 23, 59), now: now, in: shanghai) == "昨天")
        #expect(DisplayDate.dayHeader(at(2026, 12, 12, 8), now: now, in: shanghai) == "12月12日 周六")
        #expect(DisplayDate.dayHeader(at(2025, 12, 14, 8), now: now, in: shanghai) == "2025年12月14日 周日")
    }

    @Test("同一时刻在不同时区是不同的一天")
    func timeZones() {
        let moment = at(2026, 12, 14, 9)  // 上海 9 点 = 纽约前一天 20 点
        #expect(DisplayDate.dayKey(moment, in: shanghai) == "2026-12-14")
        #expect(DisplayDate.dayKey(moment, in: newYork) == "2026-12-13")
        #expect(DisplayDate.time(moment, in: newYork) == "20:00")
        let afternoon = at(2026, 12, 14, 14)  // 纽约当天 1 点
        #expect(DisplayDate.dayHeader(moment, now: afternoon, in: shanghai) == "今天")
        #expect(DisplayDate.dayHeader(moment, now: afternoon, in: newYork) == "昨天")
    }

    @Test("钟点、简短日期时间、完整日期时间、月份")
    func formats() {
        #expect(DisplayDate.time(at(2026, 12, 14, 7, 5), in: shanghai) == "07:05")
        #expect(DisplayDate.shortDateTime(at(2026, 12, 14, 19), now: now, in: shanghai) == "今天 19:00")
        #expect(DisplayDate.shortDateTime(at(2026, 12, 13, 19), now: now, in: shanghai) == "昨天 19:00")
        #expect(DisplayDate.shortDateTime(at(2026, 12, 15, 9), now: now, in: shanghai) == "明天 09:00")
        #expect(DisplayDate.shortDateTime(at(2026, 12, 18, 19), now: now, in: shanghai) == "周五 19:00")
        #expect(DisplayDate.shortDateTime(at(2026, 12, 25, 19), now: now, in: shanghai) == "12月25日 19:00")
        #expect(DisplayDate.shortDateTime(at(2026, 12, 1, 8), now: now, in: shanghai) == "12月1日 08:00")
        #expect(DisplayDate.shortDateTime(at(2027, 1, 3, 8), now: now, in: shanghai) == "2027年1月3日 08:00")
        #expect(DisplayDate.dateTime(at(2026, 3, 4, 14, 5), in: shanghai) == "2026年3月4日 14:05")
        #expect(DisplayDate.monthKey(at(2026, 3, 4), in: shanghai) == "2026-03")
        #expect(DisplayDate.weekday(now, in: shanghai) == "周一")
        #expect(DisplayDate.dayDifference(at(2026, 12, 20), from: now, in: shanghai) == 6)
    }
}
