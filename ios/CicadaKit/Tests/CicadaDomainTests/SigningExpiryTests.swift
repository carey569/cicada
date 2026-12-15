import CicadaDomain
import Foundation
import Testing

private let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .gmt

/// 上海时间的某一刻。
private func at(_ year: Int, _ month: Int, _ day: Int, _ hour: Int = 0, _ minute: Int = 0) -> Date {
    let components = DateComponents(
        calendar: DisplayDate.calendar(in: shanghai), timeZone: shanghai, year: year, month: month, day: day,
        hour: hour, minute: minute)
    return components.date ?? Date(timeIntervalSince1970: 0)
}

@Suite("签名到期")
struct SigningExpiryTests {
    // 12月15日 15:29 装的，7 天后到期。
    private let expiry = SigningExpiry(expiresAt: at(2026, 12, 22, 15, 29))

    @Test("还剩几天按日历天数算")
    func daysLeft() {
        #expect(expiry.daysLeft(now: at(2026, 12, 15, 15, 30), in: shanghai) == 7)
        #expect(expiry.daysLeft(now: at(2026, 12, 15, 23, 59), in: shanghai) == 7)
        #expect(expiry.daysLeft(now: at(2026, 12, 21, 8), in: shanghai) == 1)
        #expect(expiry.daysLeft(now: at(2026, 12, 22, 8), in: shanghai) == 0)
        #expect(expiry.daysLeft(now: at(2026, 12, 23, 8), in: shanghai) == 0)
    }

    @Test("「我」页的一行")
    func summary() {
        #expect(expiry.summary(now: at(2026, 12, 15, 16), in: shanghai) == "签名 12月22日 15:29 到期（还剩 7 天）")
        #expect(expiry.summary(now: at(2026, 12, 20, 16), in: shanghai) == "签名 12月22日 15:29 到期（还剩 2 天）")
        #expect(expiry.summary(now: at(2026, 12, 21, 16), in: shanghai) == "签名 12月22日 15:29 到期（明天）")
        #expect(expiry.summary(now: at(2026, 12, 22, 9), in: shanghai) == "签名 12月22日 15:29 到期（今天）")
        #expect(expiry.summary(now: at(2026, 12, 22, 15, 29), in: shanghai) == "签名 12月22日 15:29 已到期")
        // 跨年时写上年份。
        let nextYear = SigningExpiry(expiresAt: at(2027, 1, 3, 9, 5))
        #expect(nextYear.summary(now: at(2026, 12, 28, 9), in: shanghai) == "签名 2027年1月3日 09:05 到期（还剩 6 天）")
    }

    @Test("快到期时醒目")
    func urgent() {
        #expect(!expiry.isUrgent(now: at(2026, 12, 20, 16), in: shanghai))
        #expect(expiry.isUrgent(now: at(2026, 12, 21, 16), in: shanghai))
        #expect(expiry.isUrgent(now: at(2026, 12, 23), in: shanghai))
        #expect(expiry.isExpired(now: at(2026, 12, 23)))
        #expect(!expiry.isExpired(now: at(2026, 12, 22, 15, 28)))
    }

    @Test("到期前一天的同一时刻提醒；过了这个时刻就不提醒")
    func reminder() {
        #expect(expiry.reminderDate(now: at(2026, 12, 15, 16)) == at(2026, 12, 21, 15, 29))
        #expect(expiry.reminderDate(now: at(2026, 12, 21, 15, 28)) == at(2026, 12, 21, 15, 29))
        #expect(expiry.reminderDate(now: at(2026, 12, 21, 15, 29)) == nil)
        #expect(expiry.reminderDate(now: at(2026, 12, 23)) == nil)
    }

    @Test("提醒的内容说清到期时刻和怎么重新安装")
    func reminderText() {
        let body = expiry.reminderBody(in: shanghai)
        #expect(body.hasPrefix("签名明天 15:29 到期"))
        #expect(body.contains("连到 Mac"))
        #expect(body.contains("Xcode"))
        #expect(SigningExpiry.reminderTitle == "Cicada 的签名明天到期")
    }
}
