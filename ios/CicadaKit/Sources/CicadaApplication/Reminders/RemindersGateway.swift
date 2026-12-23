import CicadaDomain
import Foundation

/// 提醒接口（`/api/v1/reminders`）。
public protocol RemindersGateway: Sendable {
    /// 按分组取一页提醒（`GET /api/v1/reminders?group=…`）。
    func reminders(group: ReminderGroup, page: Int, pageSize: Int) async throws -> ReminderPage

    /// 提醒页的全部四个分组（并发请求 `attention`、`upcoming`、`recurring`、`history`）。
    func sections() async throws -> ReminderSections

    /// 取一条提醒的详情（`GET /api/v1/reminders/{id}`）。
    func reminder(id: String) async throws -> ReminderDetail

    /// 新建提醒（`POST /api/v1/reminders`）。
    func create(_ input: CreateReminderInput) async throws -> ReminderItem

    /// 修改提醒（`PATCH /api/v1/reminders/{id}`，只发变动的字段）。
    func update(id: String, patch: UpdateReminderPatch, timeZone: TimeZone) async throws -> ReminderItem

    /// 完成提醒（`POST /api/v1/reminders/{id}/complete`）。
    func complete(id: String) async throws -> ReminderItem

    /// 推迟提醒（`POST /api/v1/reminders/{id}/snooze`）。
    func snooze(id: String, choice: SnoozeChoice) async throws -> ReminderItem

    /// 删除（取消）提醒（`DELETE /api/v1/reminders/{id}`）。
    func cancel(id: String) async throws
}

extension RemindersGateway {
    /// 默认取第一页。
    public func reminders(group: ReminderGroup, pageSize: Int) async throws -> ReminderPage {
        try await reminders(group: group, page: 1, pageSize: pageSize)
    }

    /// 并发拉取提醒页四个分组（待处理/错过、即将到来、重复最多各 100 条，已完成最近 20 条，和网页版一致）。
    public func sections() async throws -> ReminderSections {
        async let attention = reminders(group: .attention, page: 1, pageSize: 100)
        async let upcoming = reminders(group: .upcoming, page: 1, pageSize: 100)
        async let recurring = reminders(group: .recurring, page: 1, pageSize: 100)
        async let history = reminders(group: .history, page: 1, pageSize: 20)
        return try await ReminderSections(
            attention: attention,
            upcoming: upcoming,
            recurring: recurring,
            history: history
        )
    }
}
