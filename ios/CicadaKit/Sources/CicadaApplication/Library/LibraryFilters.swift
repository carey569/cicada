import CicadaDomain
import Foundation

/// 库的筛选条件：搜索词、类型、标签、时间（和网页版 `RecordFilters` 一致）。
public struct LibraryFilters: Sendable, Hashable {
    /// 已提交的搜索词（输入停 300 毫秒后提交）；空串表示不搜索。
    public var text: String
    /// 类型；nil 是「全部」。
    public var kind: RecordKind?
    /// 标签（点记录上的标签设置）；nil 是不限。
    public var tag: String?
    /// 时间范围。
    public var dateRange: RecordDateRange

    /// 创建。
    public init(text: String = "", kind: RecordKind? = nil, tag: String? = nil, dateRange: RecordDateRange = .all) {
        self.text = text
        self.kind = kind
        self.tag = tag
        self.dateRange = dateRange
    }

    /// 有没有任何筛选（决定空列表的提示语）。
    public var hasFilters: Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || kind != nil || tag != nil
            || !dateRange.isAll
    }

    /// 换算成列表接口的查询条件。时间范围按用户时区换算（`until` 是结束那天的次日 0 点）。
    public func query(
        page: Int = 1,
        pageSize: Int = RecordQuery.defaultPageSize,
        now: Date = Date(),
        timeZone: TimeZone
    ) -> RecordQuery {
        let bounds = dateRange.bounds(now: now, in: timeZone)
        let trimmedText = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedTag = tag?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return RecordQuery(
            text: trimmedText.isEmpty ? nil : trimmedText,
            kinds: kind.map { [$0] } ?? [],
            tags: trimmedTag.isEmpty ? [] : [trimmedTag],
            since: bounds.since,
            until: bounds.until,
            page: page,
            pageSize: pageSize
        )
    }
}
