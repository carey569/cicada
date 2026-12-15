import CicadaApplication
import CicadaDomain
import Foundation
import Testing

private struct Row: Identifiable, Equatable {
    let id: String
    var title = ""
}

private func rows(_ ids: String...) -> [Row] {
    ids.map { Row(id: $0) }
}

@Suite("库的筛选条件")
struct LibraryFiltersTests {
    private let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .gmt
    private let now = Date(timeIntervalSince1970: 1_797_300_000)  // 2026-12-15T10:00:00+08:00

    @Test("默认：不筛选，第一页 20 条")
    func defaults() {
        let filters = LibraryFilters()
        #expect(!filters.hasFilters)
        let query = filters.query(now: now, timeZone: shanghai)
        #expect(query == RecordQuery())
        #expect(!query.isSearch)
    }

    @Test("搜索词、类型、标签、时间都换算进查询")
    func everything() {
        let filters = LibraryFilters(text: "开会", kind: .audio, tag: "工作", dateRange: .last7Days)
        #expect(filters.hasFilters)
        let query = filters.query(page: 3, now: now, timeZone: shanghai)
        #expect(query.searchText == "开会")
        #expect(query.kinds == [.audio])
        #expect(query.tags == ["工作"])
        #expect(query.since == RecordDateRange.last7Days.bounds(now: now, in: shanghai).since)
        #expect(query.until == nil)
        #expect(query.page == 3)
        #expect(query.pageSize == 20)
    }

    @Test("自定义时间带结束；空白的搜索词和标签不算筛选")
    func customAndBlank() {
        let custom = RecordDateRange.custom(start: now, end: now)
        let query = LibraryFilters(dateRange: custom).query(now: now, timeZone: shanghai)
        #expect(query.since == custom.bounds(in: shanghai).since)
        #expect(query.until == custom.bounds(in: shanghai).until)

        let blank = LibraryFilters(text: "   ", tag: "  ")
        #expect(blank.query(timeZone: shanghai).tags.isEmpty)
        #expect(!blank.query(timeZone: shanghai).isSearch)
        #expect(LibraryFilters(text: "  ").hasFilters == false)
        #expect(LibraryFilters(tag: "x").hasFilters)
        #expect(LibraryFilters(dateRange: .last30Days).hasFilters)
    }
}

@Suite("按页加载的列表")
struct PagedListTests {
    @Test("第一页、下一页；下一页里已经有的条目去掉")
    func paging() {
        var list = PagedList<Row>()
        #expect(list.isUnloaded)
        #expect(list.nextPage == 1)
        list.setFirstPage(rows("5", "4", "3"), total: 6, hasMore: true)
        #expect(list.loadedPages == 1)
        #expect(list.hasMore)
        // 两页之间新记了一条，第 2 页从「3」开始
        list.appendPage(rows("3", "2", "1"), total: 7, hasMore: false)
        #expect(list.items.map(\.id) == ["5", "4", "3", "2", "1"])
        #expect(list.loadedPages == 2)
        #expect(list.total == 7)
        #expect(!list.hasMore)
        #expect(list.nextPage == 3)
    }

    @Test("刷新已经加载的几页；重新加载回到第一页")
    func refresh() {
        var list = PagedList<Row>()
        list.setFirstPage(rows("3", "2"), total: 4, hasMore: true)
        list.appendPage(rows("1", "0"), total: 4, hasMore: false)
        list.replacePages([rows("6", "3"), rows("3", "2"), rows("1", "0")], total: 6, hasMore: false)
        #expect(list.items.map(\.id) == ["6", "3", "2", "1", "0"])
        #expect(list.loadedPages == 3)
        list.setFirstPage(rows("9"), total: 1, hasMore: false)
        #expect(list.items.map(\.id) == ["9"])
        #expect(list.loadedPages == 1)
    }

    @Test("换掉、去掉某一条")
    func updateAndRemove() {
        var list = PagedList<Row>()
        list.setFirstPage(rows("2", "1"), total: 10, hasMore: true)
        let updated = list.update(Row(id: "1", title: "新"))
        let updatedMissing = list.update(Row(id: "9"))
        #expect(updated)
        #expect(!updatedMissing)
        #expect(list.item(id: "1")?.title == "新")
        let removed = list.remove(id: "2")
        let removedAgain = list.remove(id: "2")
        #expect(removed)
        #expect(!removedAgain)
        #expect(list.items.map(\.id) == ["1"])
        #expect(list.total == 9)
    }
}
