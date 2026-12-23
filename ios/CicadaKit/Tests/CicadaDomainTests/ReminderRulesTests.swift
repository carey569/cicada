import CicadaDomain
import Foundation
import Testing

private let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .gmt

private func shanghaiDate(_ year: Int, _ month: Int, _ day: Int, _ hour: Int = 9, _ minute: Int = 0) throws -> Date {
    let calendar = DisplayDate.calendar(in: shanghai)
    return try #require(
        calendar.date(from: DateComponents(year: year, month: month, day: day, hour: hour, minute: minute))
    )
}

private func makeReminder(
    id: String = "1",
    title: String = "开会",
    note: String? = nil,
    status: ReminderState = .active,
    fireAt: Date,
    rrule: String? = nil,
    recurrenceLabel: String? = nil,
    dueAt: Date? = nil,
    nextFireAt: Date? = nil,
    advance: [String] = [],
    advanceLabel: String? = nil,
    nextNoticeAt: Date? = nil,
    lastFiredAt: Date? = nil,
    sourceRecordId: String? = nil
) -> ReminderItem {
    ReminderItem(
        id: id,
        title: title,
        note: note,
        status: status,
        timeZoneIdentifier: "Asia/Shanghai",
        fireAt: fireAt,
        rrule: rrule,
        recurrenceLabel: recurrenceLabel,
        dueAt: dueAt,
        nextFireAt: nextFireAt,
        advance: advance,
        advanceLabel: advanceLabel,
        nextNoticeAt: nextNoticeAt,
        snoozeUntil: nil,
        lastFiredAt: lastFiredAt,
        source: .manual,
        sourceRecordId: sourceRecordId,
        sourceMessageId: nil,
        fireCount: 0
    )
}

@Suite("公历转农历")
struct LunarCalendarTests {
    @Test("春节、闰月与边界年份和后端/网页版一致")
    func conversion() {
        // 2026-02-17 是农历丙午年正月初一
        #expect(LunarCalendar.toLunar(year: 2026, month: 2, day: 17) == LunarDate(month: 1, isLeap: false, day: 1))
        // 2027-02-06 是正月初一（浏览器 Intl 会误算成腊月三十）
        #expect(LunarCalendar.toLunar(year: 2027, month: 2, day: 6) == LunarDate(month: 1, isLeap: false, day: 1))
        // 2025 年闰六月：2025-07-25 是闰六月初一
        let leap = LunarCalendar.toLunar(year: 2025, month: 7, day: 25)
        #expect(leap == LunarDate(month: 6, isLeap: true, day: 1))
        #expect(leap?.monthName == "闰六月")
        #expect(leap?.dayName == "初一")
        #expect(leap?.rruleMonthCode == "6L")
        // 超出数据范围返回 nil
        #expect(LunarCalendar.toLunar(year: 1899, month: 12, day: 31) == nil)
        #expect(LunarCalendar.toLunar(year: 2102, month: 1, day: 1) == nil)
    }
}

@Suite("提醒重复规则与提前提醒")
struct ReminderRecurrenceTests {
    @Test("RRULE 与预设选项互转（含农历和相同钟点的 BYHOUR/BYMINUTE）")
    func rruleRoundTrip() throws {
        // 2026-12-23 周三 08:30
        let date = try shanghaiDate(2026, 12, 23, 8, 30)
        #expect(ReminderRecurrence.repeatToRrule(.none, date: date, in: shanghai) == nil)
        #expect(ReminderRecurrence.repeatToRrule(.daily, date: date, in: shanghai) == "FREQ=DAILY")
        #expect(
            ReminderRecurrence.repeatToRrule(.weekdays, date: date, in: shanghai)
                == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
        )
        #expect(ReminderRecurrence.repeatToRrule(.weekly, date: date, in: shanghai) == "FREQ=WEEKLY;BYDAY=WE")
        #expect(ReminderRecurrence.repeatToRrule(.monthly, date: date, in: shanghai) == "FREQ=MONTHLY;BYMONTHDAY=23")
        #expect(
            ReminderRecurrence.repeatToRrule(.yearly, date: date, in: shanghai)
                == "FREQ=YEARLY;BYMONTH=12;BYMONTHDAY=23"
        )

        // 写死的 BYHOUR/BYMINUTE 与提醒钟点一致时仍识别为预设
        #expect(
            ReminderRecurrence.rruleToRepeat(
                "RRULE:FREQ=DAILY;BYHOUR=8;BYMINUTE=30;INTERVAL=1",
                date: date,
                in: shanghai
            ) == .daily
        )
        // 不同钟点的 BYHOUR 归为自定义
        #expect(
            ReminderRecurrence.rruleToRepeat("FREQ=DAILY;BYHOUR=9;BYMINUTE=30", date: date, in: shanghai) == .custom
        )

        // 农历每年重复（含闰月 6L）
        let leapDate = try shanghaiDate(2025, 7, 25, 9, 0)
        let lunarRule = ReminderRecurrence.repeatToRrule(.lunarYearly, date: leapDate, in: shanghai)
        #expect(lunarRule == "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=6L;BYMONTHDAY=1")
        #expect(ReminderRecurrence.rruleToRepeat(lunarRule, date: leapDate, in: shanghai) == .lunarYearly)
        #expect(ReminderRecurrence.describeRepeat(.lunarYearly, date: leapDate, in: shanghai) == "每年农历闰六月初一")
    }

    @Test("提前提醒解析、描述与去重排序")
    func advance() {
        #expect(ReminderAdvance.durationMinutes("P30D") == 30 * 24 * 60)
        #expect(ReminderAdvance.durationMinutes("p1w") == 7 * 24 * 60)
        #expect(ReminderAdvance.durationMinutes("PT1H30M") == 90)
        #expect(ReminderAdvance.durationMinutes("P1M") == nil)
        #expect(ReminderAdvance.durationMinutes("P0D") == nil)

        #expect(ReminderAdvance.describeDuration("P7D") == "1 周")
        #expect(ReminderAdvance.describeDuration("P30D") == "30 天")
        #expect(ReminderAdvance.describeDuration("PT2H") == "2 小时")
        #expect(ReminderAdvance.describeDuration("P1DT12H") == "1 天 12 小时")
        #expect(ReminderAdvance.sort(["P7D", "PT2H", "P30D", "P1W", "bad"]) == ["P30D", "P7D", "PT2H"])
    }
}

@Suite("提醒操作与表单差异")
struct ReminderFormAndActionTests {
    @Test("推迟条件：单次看 fired/missed，重复看 24 小时内触发过")
    func snoozeEligibility() throws {
        let now = try shanghaiDate(2026, 12, 23, 15, 0)
        let activeSingle = makeReminder(status: .active, fireAt: now.addingTimeInterval(3600))
        let firedSingle = makeReminder(status: .fired, fireAt: now.addingTimeInterval(-600))
        let recentRecurring = makeReminder(
            status: .active,
            fireAt: now,
            rrule: "FREQ=DAILY",
            lastFiredAt: now.addingTimeInterval(-3600)
        )
        let staleRecurring = makeReminder(
            status: .active,
            fireAt: now,
            rrule: "FREQ=DAILY",
            lastFiredAt: now.addingTimeInterval(-90_000)
        )
        #expect(!activeSingle.canSnooze(now: now))
        #expect(firedSingle.canSnooze(now: now))
        #expect(recentRecurring.canSnooze(now: now))
        #expect(!staleRecurring.canSnooze(now: now))
    }

    @Test("编辑表单：只改标题时不发 fireAt 和 rrule；清空备注与取消重复时显式标记 clear")
    func formDiff() throws {
        let fire = try shanghaiDate(2026, 12, 24, 9, 0)
        let existing = makeReminder(
            title: "交周报",
            note: "发给组长",
            fireAt: fire,
            rrule: "FREQ=WEEKLY;BYDAY=TH",
            dueAt: fire,
            advance: ["PT30M"]
        )
        let initial = ReminderFormState.from(existing, fallbackTimeZone: shanghai)
        #expect(initial.repeatOption == .weekly)

        var titleOnly = initial
        titleOnly.title = "  交本周周报  "
        let patch1 = try titleOnly.toUpdatePatch(comparedTo: initial, in: shanghai)
        #expect(patch1 == UpdateReminderPatch(title: "交本周周报"))

        var clearNoteAndRepeat = initial
        clearNoteAndRepeat.note = "   "
        clearNoteAndRepeat.repeatOption = .none
        let patch2 = try clearNoteAndRepeat.toUpdatePatch(comparedTo: initial, in: shanghai)
        #expect(
            patch2
                == UpdateReminderPatch(
                    note: .clear,
                    fireAt: fire,
                    rrule: .clear
                )
        )
    }
}

@Suite("提醒本地通知排程规划")
struct ReminderNotificationPlannerTests {
    @Test("按触发时间从近到远排正式提醒与提前提醒，文案与服务端一致")
    func planNotifications() throws {
        let now = try shanghaiDate(2026, 12, 23, 7, 0)
        let birthdayDue = try shanghaiDate(2026, 12, 30, 8, 0)
        let birthdayAdvance = try shanghaiDate(2026, 12, 23, 8, 0)
        let meetingFire = try shanghaiDate(2026, 12, 23, 15, 30)

        let meeting = makeReminder(
            id: "10",
            title: "项目评审",
            fireAt: meetingFire,
            nextFireAt: meetingFire,
            sourceRecordId: "88"
        )
        let birthday = makeReminder(
            id: "20",
            title: "爸爸生日",
            fireAt: birthdayDue,
            rrule: "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=22",
            recurrenceLabel: "每年农历十一月廿二 08:00",
            dueAt: birthdayDue,
            nextFireAt: birthdayDue,
            advance: ["P7D"],
            advanceLabel: "提前 1 周",
            nextNoticeAt: birthdayAdvance
        )

        let planned = ReminderNotificationPlanner.plan(
            upcoming: [meeting],
            recurring: [birthday],
            now: now,
            limit: 10,
            fallbackTimeZone: shanghai
        )
        #expect(planned.map(\.identifier) == ["reminder.20.notice", "reminder.10.fire", "reminder.20.fire"])
        #expect(planned[0].kind == .advance)
        #expect(planned[0].title == "还有 1 周：爸爸生日")
        #expect(planned[0].body == "12 月 30 日 周三 08:00 · 每年农历十一月廿二 08:00")
        #expect(planned[1].kind == .fire)
        #expect(planned[1].title == "提醒：项目评审")
        #expect(planned[1].body == "15:30 · 来自记录 #88")
        #expect(!ReminderNotificationPlanner.isScheduledReminderIdentifier("signing.expiry"))
        #expect(!ReminderNotificationPlanner.isScheduledReminderIdentifier("reminder.test"))
        #expect(ReminderNotificationPlanner.isScheduledReminderIdentifier("reminder.10.fire"))
    }
}
