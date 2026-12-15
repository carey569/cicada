import Foundation

/// 按页加载的列表（库的记录、相册）：滚到底加载下一页，定时刷新已经加载的几页。
///
/// 两页之间有新内容插到最前面时，下一页会带上已经显示过的条目，这里按 ID 去重，保证列表里的 ID 不重复。
public struct PagedList<Item: Identifiable> {
    /// 已经加载的条目（去重后）。
    public private(set) var items: [Item] = []
    /// 已经加载了几页。
    public private(set) var loadedPages = 0
    /// 服务器给的总数。
    public private(set) var total = 0
    /// 后面还有没有下一页。
    public private(set) var hasMore = false

    /// 创建空的。
    public init() {}

    /// 一页都没加载过。
    public var isUnloaded: Bool { loadedPages == 0 }

    /// 下一页的页码。
    public var nextPage: Int { loadedPages + 1 }

    /// 换成第一页（重新加载）。
    public mutating func setFirstPage(_ page: [Item], total: Int, hasMore: Bool) {
        items = []
        append(page)
        loadedPages = 1
        self.total = total
        self.hasMore = hasMore
    }

    /// 接上下一页。
    public mutating func appendPage(_ page: [Item], total: Int, hasMore: Bool) {
        append(page)
        loadedPages += 1
        self.total = total
        self.hasMore = hasMore
    }

    /// 刷新后，用重新取到的几页（从第 1 页起）换掉现有内容。
    public mutating func replacePages(_ pages: [[Item]], total: Int, hasMore: Bool) {
        items = []
        for page in pages {
            append(page)
        }
        loadedPages = pages.count
        self.total = total
        self.hasMore = hasMore
    }

    /// 换掉同一个 ID 的条目；没有时什么都不做。
    ///
    /// - Returns: 有没有换。
    @discardableResult
    public mutating func update(_ item: Item) -> Bool {
        guard let index = items.firstIndex(where: { $0.id == item.id }) else { return false }
        items[index] = item
        return true
    }

    /// 去掉某个 ID 的条目（删除后）。
    ///
    /// - Returns: 有没有去掉。
    @discardableResult
    public mutating func remove(id: Item.ID) -> Bool {
        guard let index = items.firstIndex(where: { $0.id == id }) else { return false }
        items.remove(at: index)
        total = max(total - 1, items.count)
        return true
    }

    /// 某个 ID 的条目。
    public func item(id: Item.ID) -> Item? {
        items.first { $0.id == id }
    }

    private mutating func append(_ page: [Item]) {
        var seen = Set(items.map(\.id))
        for item in page where seen.insert(item.id).inserted {
            items.append(item)
        }
    }
}

extension PagedList: Sendable where Item: Sendable {}
extension PagedList: Equatable where Item: Equatable {}
