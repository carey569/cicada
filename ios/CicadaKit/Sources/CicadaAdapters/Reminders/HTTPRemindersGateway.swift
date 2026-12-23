import CicadaApplication
import CicadaDomain
import Foundation

/// 用 HTTP 实现的提醒接口。
public struct HTTPRemindersGateway: RemindersGateway {
    private let client: APIClient

    /// 创建。
    public init(client: APIClient) {
        self.client = client
    }

    public func reminders(group: ReminderGroup, page: Int, pageSize: Int) async throws -> ReminderPage {
        var query = APIQuery()
        query.add("group", group.rawValue)
        query.add("page", page)
        query.add("pageSize", pageSize)
        return try await client.send(.get("/api/v1/reminders", query: query), as: ReminderPageDTO.self).toDomain()
    }

    public func reminder(id: String) async throws -> ReminderDetail {
        try await client.send(.get(Self.path(id)), as: ReminderDetailDTO.self).toDomain()
    }

    public func create(_ input: CreateReminderInput) async throws -> ReminderItem {
        let request = try APIRequest.post("/api/v1/reminders", json: CreateReminderBody(input))
        return try await client.send(request, as: ReminderDTO.self).toDomain()
    }

    public func update(id: String, patch: UpdateReminderPatch, timeZone: TimeZone) async throws -> ReminderItem {
        let request = try APIRequest.patch(Self.path(id), json: UpdateReminderBody(patch: patch, timeZone: timeZone))
        return try await client.send(request, as: ReminderDTO.self).toDomain()
    }

    public func complete(id: String) async throws -> ReminderItem {
        let request = try APIRequest.post("\(Self.path(id))/complete", json: [String: String]())
        return try await client.send(request, as: ReminderDTO.self).toDomain()
    }

    public func snooze(id: String, choice: SnoozeChoice) async throws -> ReminderItem {
        let request = try APIRequest.post("\(Self.path(id))/snooze", json: SnoozeReminderBody(choice))
        return try await client.send(request, as: ReminderDTO.self).toDomain()
    }

    public func cancel(id: String) async throws {
        try await client.send(.delete(Self.path(id)))
    }

    private static func path(_ id: String) -> String {
        "/api/v1/reminders/\(APIPath.segment(id))"
    }
}
