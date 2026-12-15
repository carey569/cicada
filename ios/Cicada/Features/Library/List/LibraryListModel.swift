import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 「库」列表的状态：搜索词、筛选条件、分页加载的记录（和网页版 `RecordListPage` 一致）。
@MainActor
@Observable
final class LibraryListModel: LibraryEventObserver {
    /// 搜索框里正在输入的文字（停 300 毫秒后提交成 ``LibraryFilters/text``）。
    var searchText = ""
    /// 当前的筛选条件。
    private(set) var filters = LibraryFilters()
    /// 分页加载的记录。
    let pager = LibraryPager<RecordPage>()

    @ObservationIgnored private let records: any RecordsGateway
    @ObservationIgnored private let session: SessionStore

    init(environment: AppEnvironment = .shared) {
        records = environment.records
        session = environment.session
        pager.setFetch { [weak self] page in
            guard let self else { throw CancellationError() }
            let query = self.filters.query(page: page, timeZone: self.session.timeZone)
            return try await self.records.records(query)
        }
        LibraryEvents.shared.observe(self)
    }

    /// 已经加载的记录。
    var items: [RecordItem] { pager.list.items }

    /// 有记录在识别中（页面可见时每 3 秒刷新）。
    var hasProcessing: Bool { items.contains { $0.isProcessing } }

    /// 搜索时部分检索路不可用（显示提示条）。
    var isDegraded: Bool { pager.firstPage?.isSemanticSearchDegraded ?? false }

    /// 空列表的提示（和网页版一致）。
    var emptyMessage: String {
        filters.hasFilters ? "没有找到相关记录，换个说法试试" : "还没有记录。去「记」页写点什么吧。"
    }

    // MARK: - 筛选

    /// 提交搜索词（输入停 300 毫秒后，或按了搜索键）。
    func commitSearch() {
        let text = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard text != filters.text else { return }
        filters.text = text
        pager.restart()
    }

    /// 选类型；nil 是「全部」。
    func setKind(_ kind: RecordKind?) {
        guard filters.kind != kind else { return }
        filters.kind = kind
        pager.restart()
    }

    /// 按标签筛选（点记录上的标签）；nil 去掉。
    func setTag(_ tag: String?) {
        guard filters.tag != tag else { return }
        filters.tag = tag
        pager.restart()
    }

    /// 选时间范围。
    func setDateRange(_ range: RecordDateRange) {
        guard filters.dateRange != range else { return }
        filters.dateRange = range
        pager.restart()
    }

    // MARK: - LibraryEventObserver

    func handle(_ event: LibraryEvent) {
        switch event {
        case .recordUpdated(let item):
            // 保留搜索结果里原来的命中片段；回到列表时会整体刷新一次。
            let match = pager.item(id: item.id)?.match
            pager.update(item.replacingMatch(match))
        case .recordDeleted(let id):
            pager.remove(id: id)
        case .albumsChanged, .albumRemoved:
            return
        }
    }
}
