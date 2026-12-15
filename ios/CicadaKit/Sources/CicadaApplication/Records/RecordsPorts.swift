import CicadaDomain
import Foundation

/// 记录列表 / 搜索的查询条件（`GET /records`）。
public struct RecordQuery: Sendable, Equatable {
    /// 默认每页条数。
    public static let defaultPageSize = 20

    /// 搜索词；不为空时走混合检索，结果带 ``RecordItem/match``。
    public var text: String?
    /// 类型（任一）。
    public var kinds: [RecordKind]
    /// 标签（全部包含）。
    public var tags: [String]
    /// 记下时间不早于。
    public var since: Date?
    /// 记下时间早于。
    public var until: Date?
    /// 加工状态（任一）；只在不带搜索词时可用，带搜索词时忽略。
    public var statuses: [RecordStatus]
    /// 页码，从 1 开始。
    public var page: Int
    /// 每页条数（最大 100）。
    public var pageSize: Int

    /// 创建。
    public init(
        text: String? = nil,
        kinds: [RecordKind] = [],
        tags: [String] = [],
        since: Date? = nil,
        until: Date? = nil,
        statuses: [RecordStatus] = [],
        page: Int = 1,
        pageSize: Int = RecordQuery.defaultPageSize
    ) {
        self.text = text
        self.kinds = kinds
        self.tags = tags
        self.since = since
        self.until = until
        self.statuses = statuses
        self.page = page
        self.pageSize = pageSize
    }

    /// 去掉首尾空白后的搜索词；没有时为 nil。
    public var searchText: String? {
        guard let trimmed = text?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    /// 是不是搜索（带搜索词）。
    public var isSearch: Bool { searchText != nil }

    /// 同样的条件，换一页。
    public func page(_ page: Int) -> RecordQuery {
        var copy = self
        copy.page = page
        return copy
    }
}

/// 记录接口（读取和简单操作；新建记录和上传文件由「记」的离线队列负责）。
public protocol RecordsGateway: Sendable {
    /// 列表或搜索的一页（`GET /records`）。
    func records(_ query: RecordQuery) async throws -> RecordPage

    /// 记录详情（`GET /records/{id}`）。
    ///
    /// - Parameter contentOffset: 正文从哪里开始（码点）；「加载更多正文」时传上一段的 ``RecordContent/nextOffset``。
    func record(id: String, contentOffset: Int) async throws -> RecordDetail

    /// 重试加工（`POST /records/{id}/retry`）。
    func retry(recordId: String) async throws -> RecordItem

    /// 把提醒建议设为提醒（`POST /records/{id}/reminder-suggestions/{sid}/accept`）。
    func acceptSuggestion(recordId: String, suggestionId: String) async throws -> RecordItem

    /// 改标题和 / 或标签（`PATCH /records/{id}`）；nil 表示不改。
    func update(recordId: String, title: String?, tags: [String]?) async throws -> RecordItem

    /// 删除（`DELETE /records/{id}`），一并取消还没触发的提醒。
    func delete(recordId: String) async throws -> RecordDeletion
}

extension RecordsGateway {
    /// 记录详情，从正文开头取。
    public func record(id: String) async throws -> RecordDetail {
        try await record(id: id, contentOffset: 0)
    }
}
