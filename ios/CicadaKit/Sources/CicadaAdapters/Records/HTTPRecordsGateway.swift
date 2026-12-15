import CicadaApplication
import CicadaDomain
import Foundation

/// 用 HTTP 实现的记录接口。
public struct HTTPRecordsGateway: RecordsGateway {
    private let client: APIClient

    /// 创建。
    public init(client: APIClient) {
        self.client = client
    }

    public func records(_ query: RecordQuery) async throws -> RecordPage {
        try await client.send(.get("/api/v1/records", query: Self.parameters(for: query)), as: RecordPageDTO.self)
            .toDomain()
    }

    public func record(id: String, contentOffset: Int) async throws -> RecordDetail {
        var query = APIQuery()
        if contentOffset > 0 { query.add("contentOffset", contentOffset) }
        return try await client.send(.get(Self.path(id), query: query), as: RecordDetailDTO.self).toDomain()
    }

    public func retry(recordId: String) async throws -> RecordItem {
        try await client.send(.post("\(Self.path(recordId))/retry"), as: RecordDTO.self).toDomain()
    }

    public func acceptSuggestion(recordId: String, suggestionId: String) async throws -> RecordItem {
        let path = "\(Self.path(recordId))/reminder-suggestions/\(APIPath.segment(suggestionId))/accept"
        return try await client.send(.post(path), as: RecordDTO.self).toDomain()
    }

    public func update(recordId: String, title: String?, tags: [String]?) async throws -> RecordItem {
        let request = try APIRequest.patch(Self.path(recordId), json: RecordUpdateBody(title: title, tags: tags))
        return try await client.send(request, as: RecordDTO.self).toDomain()
    }

    public func delete(recordId: String) async throws -> RecordDeletion {
        let result = try await client.send(.delete(Self.path(recordId)), as: RecordDeletionDTO.self)
        return RecordDeletion(remindersCancelled: result.remindersCancelled, remindersKept: result.remindersKept)
    }

    /// 查询条件 → 查询参数（和网页版一致：类型、标签按重复的键；时间是 RFC 3339）。
    static func parameters(for query: RecordQuery) -> APIQuery {
        var parameters = APIQuery()
        parameters.add("q", query.searchText)
        parameters.add("kind", query.kinds.map(\.rawValue))
        parameters.add("tag", query.tags)
        parameters.add("since", query.since)
        parameters.add("until", query.until)
        if !query.isSearch {
            parameters.add("status", query.statuses.map(\.rawValue))
        }
        parameters.add("page", query.page)
        parameters.add("pageSize", query.pageSize)
        return parameters
    }

    private static func path(_ id: String) -> String {
        "/api/v1/records/\(APIPath.segment(id))"
    }
}
