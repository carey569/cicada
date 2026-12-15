import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 一页数据（记录列表、相册列表）。
protocol LibraryPageContent: Sendable {
    associatedtype Item: Identifiable & Sendable

    /// 这一页的条目。
    var items: [Item] { get }
    /// 总数。
    var total: Int { get }
    /// 后面还有没有下一页。
    var hasMore: Bool { get }
}

extension RecordPage: LibraryPageContent {}
extension AlbumPage: LibraryPageContent {}

/// 按页加载的列表的状态（和网页版 `useInfiniteQuery` 的用法一致）：
/// 第一次出现时加载第一页，滚到底加载下一页，下拉刷新，定时或回到页面时刷新已经加载的几页。
///
/// 每次重新加载换一个「代」，旧请求回来的结果直接丢掉。
@MainActor
@Observable
final class LibraryPager<Page: LibraryPageContent> {
    /// 第一页的加载状态。
    enum Phase: Equatable {
        /// 还没加载（或被取消，下次出现时再加载）。
        case idle
        /// 正在加载第一页（列表是空的）。
        case loading
        /// 加载好了。
        case loaded
        /// 第一页加载失败。
        case failed(String)
    }

    typealias Fetch = @MainActor (Int) async throws -> Page

    /// 第一页的加载状态。
    private(set) var phase: Phase = .idle
    /// 已经加载的条目。
    private(set) var list = PagedList<Page.Item>()
    /// 最近一次取到的第一页（看「检索降级」「整理中」这类只有第一页有意义的状态）。
    private(set) var firstPage: Page?
    /// 正在加载下一页。
    private(set) var isLoadingMore = false
    /// 加载下一页失败的提示；有它时不再自动加载，等用户点「重试」。
    private(set) var loadMoreError: String?
    /// 正在刷新已经加载的几页。
    private(set) var isRefreshing = false
    /// 下拉刷新失败的提示（列表已经有内容时）。
    var errorMessage: String?

    @ObservationIgnored private var fetch: Fetch?
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var loadTask: Task<Void, Never>?
    @ObservationIgnored private var loadedAt: Date?

    /// 回到页面时，离上次加载不到这么久就不再刷新（刚加载完又出现时不重复请求）。
    private static var freshInterval: TimeInterval { 2 }

    /// 设置取一页的方法（页码从 1 开始）。在拥有者初始化完之后设置，方法里读拥有者当前的筛选条件。
    func setFetch(_ fetch: @escaping Fetch) {
        self.fetch = fetch
    }

    /// 页面出现：没加载过就加载第一页；加载过就刷新已经加载的几页（新记的、在别处改过的都能看到）。
    func appeared() async {
        switch phase {
        case .idle:
            await load(clearing: true)
        case .loaded:
            if let loadedAt, Date().timeIntervalSince(loadedAt) < Self.freshInterval { return }
            await refresh()
        case .loading, .failed:
            return
        }
    }

    /// 条件变了：清空列表，重新加载第一页。请求由列表自己持有，页面切走也不会中断。
    func restart() {
        loadTask?.cancel()
        loadTask = Task { await self.load(clearing: true) }
    }

    /// 下拉刷新：保留现有内容，重新加载第一页（后面的页滚到底时再加载）。
    func reload() async {
        await load(clearing: false)
    }

    /// 第一页失败后点「重试」。
    func retry() {
        restart()
    }

    /// 加载下一页。
    ///
    /// - Parameter automatically: 滚到底自动触发时为 true；上次失败后不自动重试，等用户点。
    func loadMore(automatically: Bool) async {
        guard let fetch, phase == .loaded, list.hasMore, !isLoadingMore, !isRefreshing else { return }
        if automatically, loadMoreError != nil { return }
        let current = generation
        isLoadingMore = true
        loadMoreError = nil
        defer { isLoadingMore = false }
        do {
            let page = try await fetch(list.nextPage)
            guard current == generation else { return }
            list.appendPage(page.items, total: page.total, hasMore: page.hasMore)
        } catch {
            guard current == generation, ErrorMessages.shouldPresent(error) else { return }
            loadMoreError = ErrorMessages.message(for: error)
        }
    }

    /// 刷新已经加载的几页（定时刷新、回到页面时）。失败时不提示，下次再试。
    func refresh() async {
        guard let fetch, phase == .loaded, !isRefreshing, !isLoadingMore, list.loadedPages > 0 else { return }
        let current = generation
        isRefreshing = true
        defer { isRefreshing = false }
        var pages: [[Page.Item]] = []
        var first: Page?
        var last: Page?
        do {
            for number in 1...list.loadedPages {
                let page = try await fetch(number)
                guard current == generation else { return }
                if number == 1 { first = page }
                pages.append(page.items)
                last = page
                if !page.hasMore { break }
            }
        } catch {
            return
        }
        guard current == generation, let first, let last else { return }
        list.replacePages(pages, total: last.total, hasMore: last.hasMore)
        firstPage = first
        loadedAt = Date()
    }

    /// 换掉同一个 ID 的条目。
    @discardableResult
    func update(_ item: Page.Item) -> Bool {
        list.update(item)
    }

    /// 去掉某个 ID 的条目。
    func remove(id: Page.Item.ID) {
        list.remove(id: id)
    }

    /// 某个 ID 的条目。
    func item(id: Page.Item.ID) -> Page.Item? {
        list.item(id: id)
    }

    private func load(clearing: Bool) async {
        guard let fetch else { return }
        generation += 1
        let current = generation
        if clearing {
            list = PagedList()
            firstPage = nil
            phase = .loading
        }
        loadMoreError = nil
        do {
            let page = try await fetch(1)
            guard current == generation else { return }
            list.setFirstPage(page.items, total: page.total, hasMore: page.hasMore)
            firstPage = page
            phase = .loaded
            loadedAt = Date()
        } catch {
            guard current == generation else { return }
            guard ErrorMessages.shouldPresent(error) else {
                // 被取消（页面切走）或令牌失效：下次出现时再加载。
                if list.isUnloaded { phase = .idle }
                return
            }
            let message = ErrorMessages.message(for: error)
            if list.isUnloaded {
                phase = .failed(message)
            } else {
                errorMessage = message
            }
        }
    }
}
