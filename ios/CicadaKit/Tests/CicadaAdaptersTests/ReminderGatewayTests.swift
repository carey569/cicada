import CicadaApplication
import CicadaDomain
import Foundation
import Testing

@testable import CicadaAdapters

extension Samples {
    /// 提醒详情（`ReminderDetailOut`）。
    static let reminderDetail = #"""
        {
          "id": "42",
          "title": "爸爸生日",
          "note": "提前订蛋糕",
          "status": "active",
          "timezone": "Asia/Shanghai",
          "fireAt": "2027-01-15T00:00:00Z",
          "rrule": "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=12;BYMONTHDAY=8",
          "recurrenceLabel": "每年农历腊月初八 08:00",
          "dueAt": "2027-01-15T00:00:00Z",
          "nextFireAt": "2027-01-15T00:00:00Z",
          "advance": ["P30D", "P7D"],
          "advanceLabel": "提前 30 天、1 周",
          "nextNoticeAt": "2027-01-08T00:00:00Z",
          "snoozeUntil": null,
          "lastFiredAt": null,
          "source": "capture",
          "sourceRecordId": "101",
          "sourceMessageId": null,
          "fireCount": 1,
          "snoozeCount": 0,
          "completedAt": null,
          "cancelledAt": null,
          "createdAt": "2026-12-10T02:00:00.123456Z",
          "updatedAt": "2026-12-10T02:00:00.123456Z",
          "fires": [
            {
              "id": "9",
              "kind": "advance",
              "occurrenceAt": "2027-01-15T00:00:00Z",
              "leadSeconds": 2592000,
              "firedAt": "2026-12-16T00:00:01Z",
              "lateSeconds": 1,
              "skippedCount": 0,
              "deliveryStatus": "sent",
              "ackAction": null,
              "ackedAt": null
            }
          ]
        }
        """#

    /// 提醒列表的一页（`Page[ReminderOut]`）。
    static let reminderPage = """
        {
          "items": [\(reminderDetail)],
          "total": 1,
          "page": 1,
          "pageSize": 100
        }
        """
}

@Suite("提醒 DTO 与接口")
struct ReminderGatewayTests {
    private let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .gmt

    @Test("解码提醒详情与触发记录")
    func decodeDetail() throws {
        let detail = try APIJSON.makeDecoder()
            .decode(ReminderDetailDTO.self, from: Data(Samples.reminderDetail.utf8))
            .toDomain()
        #expect(detail.reminder.id == "42")
        #expect(detail.reminder.title == "爸爸生日")
        #expect(detail.reminder.note == "提前订蛋糕")
        #expect(detail.reminder.status == .active)
        #expect(detail.reminder.recurrenceLabel == "每年农历腊月初八 08:00")
        #expect(detail.reminder.advance == ["P30D", "P7D"])
        #expect(detail.reminder.advanceLabel == "提前 30 天、1 周")
        #expect(detail.reminder.sourceRecordId == "101")
        #expect(detail.fires.count == 1)
        #expect(detail.fires.first?.id == "9")
    }

    @Test("增删改查、完成与推迟请求；PATCH 只发改动字段且支持显式 null")
    func operations() async throws {
        let api = TestClient { request in
            switch (request.httpMethod ?? "", request.url?.path() ?? "") {
            case ("GET", "/api/v1/reminders"):
                .ok(Samples.reminderPage)
            case ("DELETE", _):
                .ok("null")
            default:
                .ok(Samples.reminderDetail)
            }
        }
        let gateway = HTTPRemindersGateway(client: api.client)

        let page = try await gateway.reminders(group: .upcoming, page: 1, pageSize: 100)
        #expect(page.total == 1)
        #expect(api.requests[0].url?.query() == "group=upcoming&page=1&pageSize=100")

        let fireDate = try #require(RFC3339.date(from: "2026-12-25T09:00:00+08:00"))
        _ = try await gateway.create(
            CreateReminderInput(
                title: "买牛奶",
                note: nil,
                fireAt: fireDate,
                rrule: nil,
                timeZoneIdentifier: "Asia/Shanghai",
                advance: ["PT30M"]
            )
        )
        let createBody = try #require(api.body(1))
        #expect(createBody["title"] as? String == "买牛奶")
        #expect(createBody["note"] is NSNull)
        #expect(createBody["rrule"] is NSNull)
        #expect(createBody["timezone"] as? String == "Asia/Shanghai")
        #expect(createBody["advance"] as? [String] == ["PT30M"])

        // PATCH 1：只改标题，不带 note/fireAt/rrule/advance
        _ = try await gateway.update(
            id: "42",
            patch: UpdateReminderPatch(title: "给爸爸过生日"),
            timeZone: shanghai
        )
        let titlePatch = try #require(api.body(2))
        #expect(Array(titlePatch.keys) == ["title"])
        #expect(titlePatch["title"] as? String == "给爸爸过生日")

        // PATCH 2：清空备注和重复规则，JSON 里出现显式 null
        _ = try await gateway.update(
            id: "42",
            patch: UpdateReminderPatch(note: .clear, fireAt: fireDate, rrule: .clear),
            timeZone: shanghai
        )
        let clearPatch = try #require(api.body(3))
        #expect(clearPatch["note"] is NSNull)
        #expect(clearPatch["rrule"] is NSNull)
        #expect(clearPatch["fireAt"] as? String == "2026-12-25T09:00:00+08:00")
        #expect(clearPatch["title"] == nil)

        // 完成、推迟、删除
        _ = try await gateway.complete(id: "42")
        _ = try await gateway.snooze(id: "42", choice: .preset(.tenMinutes))
        try await gateway.cancel(id: "42")

        let snoozeBody = try #require(api.body(5))
        #expect(snoozeBody["option"] as? String == "10m")

        let methods = api.requests.map { "\($0.httpMethod ?? "") \($0.url?.path() ?? "")" }
        #expect(
            methods == [
                "GET /api/v1/reminders",
                "POST /api/v1/reminders",
                "PATCH /api/v1/reminders/42",
                "PATCH /api/v1/reminders/42",
                "POST /api/v1/reminders/42/complete",
                "POST /api/v1/reminders/42/snooze",
                "DELETE /api/v1/reminders/42",
            ]
        )
    }
}
