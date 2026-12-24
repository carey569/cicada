import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 「记」的时间线：最近的记录，每页 20 条，滚到底加载下一页；识别出的提醒可以撤销，建议可以设为提醒。
@MainActor
@Observable
final class CaptureTimelineModel {
    /// 加载状态。
    enum Phase: Equatable {
        /// 还没加载。
        case idle
        /// 第一页加载中。
        case loading
        /// 加载好了。
        case loaded
        /// 第一页加载失败。
        case failed(String)
    }

    /// 每页条数。
    static let pageSize = 20

    /// 记录，新的在前。
    private(set) var records: [RecordItem] = []
    /// 加载状态。
    private(set) var phase: Phase = .idle
    /// 后面还有没有。
    private(set) var hasMore = false
    /// 正在加载下一页。
    private(set) var isLoadingMore = false
    /// 正在重试加工的记录。
    private(set) var retrying: Set<String> = []
    /// 正在设为提醒的建议。
    private(set) var accepting: Set<String> = []
    /// 正在撤销的提醒。
    private(set) var undoing: Set<String> = []
    /// 已经撤销的提醒（服务器下次返回前先这样显示）。
    private(set) var undone: Set<String> = []
    /// 要弹出的错误提示。
    var message: String?

    @ObservationIgnored private let gateway: any RecordsGateway
    @ObservationIgnored private let reminders: any ReminderUndoGateway
    @ObservationIgnored private let toast: CaptureToast
    @ObservationIgnored private var loadedPages = 0
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var isRefreshing = false

    init(records: any RecordsGateway, reminders: any ReminderUndoGateway, toast: CaptureToast) {
        gateway = records
        self.reminders = reminders
        self.toast = toast
    }

    /// 有记录在识别中（页面可见时每 3 秒刷新）。
    var hasProcessing: Bool { records.contains(where: \.isProcessing) }

    // MARK: - 加载

    /// 第一次显示时加载；已经加载过时安静刷新（回到标签页能看到在别处改过的记录）。
    func loadIfNeeded() async {
        switch phase {
        case .idle, .failed:
            await reload()
        case .loaded:
            await refreshLoadedPages()
        case .loading:
            break
        }
    }

    /// 从第一页重新加载（下拉刷新）。
    func reload() async {
        generation += 1
        let current = generation
        if records.isEmpty { phase = .loading }
        do {
            let page = try await gateway.records(RecordQuery(page: 1, pageSize: Self.pageSize))
            guard current == generation else { return }
            records = page.items
            hasMore = page.hasMore
            loadedPages = 1
            phase = .loaded
        } catch {
            guard current == generation else { return }
            guard ErrorMessages.shouldPresent(error) else {
                // 页面切走（.task 被取消）或令牌失效：恢复为 idle，下次回到页面重新加载，避免永久卡在 loading。
                if records.isEmpty { phase = .idle }
                return
            }
            let text = ErrorMessages.message(for: error)
            if records.isEmpty {
                phase = .failed(text)
            } else {
                message = text
            }
        }
    }

    /// 加载下一页（滚到底时）。
    func loadMore() async {
        guard phase == .loaded, hasMore, !isLoadingMore else { return }
        isLoadingMore = true
        defer { isLoadingMore = false }
        let current = generation
        do {
            let page = try await gateway.records(RecordQuery(page: loadedPages + 1, pageSize: Self.pageSize))
            guard current == generation else { return }
            let known = Set(records.map(\.id))
            records.append(contentsOf: page.items.filter { !known.contains($0.id) })
            hasMore = page.hasMore
            loadedPages = page.page
        } catch {
            guard ErrorMessages.shouldPresent(error) else { return }
            message = ErrorMessages.message(for: error)
        }
    }

    /// 刷新已经加载的各页（识别中的定时刷新、回到前台）。失败时不提示，保留现有的。
    func refreshLoadedPages() async {
        guard phase == .loaded, !isRefreshing, !isLoadingMore else { return }
        isRefreshing = true
        defer { isRefreshing = false }
        let current = generation
        let pages = max(loadedPages, 1)
        var items: [RecordItem] = []
        var last: RecordPage?
        for number in 1...pages {
            guard let page = try? await gateway.records(RecordQuery(page: number, pageSize: Self.pageSize)) else {
                return
            }
            items.append(contentsOf: page.items)
            last = page
            if !page.hasMore { break }
        }
        guard current == generation, let last else { return }
        let processingBefore = Set(records.filter(\.isProcessing).map(\.id))
        var seen = Set<String>()
        let updated = items.filter { seen.insert($0.id).inserted }
        records = updated
        hasMore = last.hasMore
        loadedPages = last.page
        let createdReminders = updated.contains {
            processingBefore.contains($0.id) && !$0.isProcessing && !$0.reminders.isEmpty
        }
        if createdReminders {
            ReminderEvents.shared.post(.changed())
        }
    }

    /// 刚传完的记录先放进时间线（不等刷新），已有的换成新的。
    func upsert(_ record: RecordItem) {
        if let index = records.firstIndex(where: { $0.id == record.id }) {
            records[index] = record
            return
        }
        guard phase == .loaded else { return }
        let index = records.firstIndex { $0.capturedAt < record.capturedAt } ?? records.endIndex
        records.insert(record, at: index)
    }

    /// 退出登录时清空。
    func reset() {
        generation += 1
        records = []
        phase = .idle
        hasMore = false
        loadedPages = 0
        retrying = []
        accepting = []
        undoing = []
        undone = []
        message = nil
    }

    // MARK: - 操作

    /// 识别失败的重试（`POST /records/{id}/retry`）。
    func retry(_ record: RecordItem) async {
        guard retrying.insert(record.id).inserted else { return }
        defer { retrying.remove(record.id) }
        do {
            upsert(try await gateway.retry(recordId: record.id))
        } catch {
            present(error)
        }
    }

    /// 建议「设为提醒」。
    func accept(_ suggestion: ReminderSuggestion, of record: RecordItem) async {
        guard accepting.insert(suggestion.id).inserted else { return }
        defer { accepting.remove(suggestion.id) }
        do {
            upsert(try await gateway.acceptSuggestion(recordId: record.id, suggestionId: suggestion.id))
            toast.show("提醒已创建")
            ReminderEvents.shared.post(.changed(sourceRecordId: record.id))
        } catch {
            present(error)
        }
    }

    /// 「撤销」识别出的提醒。
    func undo(_ reminder: LinkedReminder) async {
        guard undoing.insert(reminder.id).inserted else { return }
        defer { undoing.remove(reminder.id) }
        do {
            try await reminders.undo(reminderId: reminder.id)
            undone.insert(reminder.id)
            toast.show("已撤销提醒")
            ReminderEvents.shared.post(.changed())
        } catch {
            present(error)
        }
    }

    /// 这个提醒是不是已经撤销了。
    func isCancelled(_ reminder: LinkedReminder) -> Bool {
        reminder.isCancelled || undone.contains(reminder.id)
    }

    private func present(_ error: any Error) {
        guard ErrorMessages.shouldPresent(error) else { return }
        message = ErrorMessages.message(for: error)
    }
}

/// 轻提示：页面顶部显示两秒半。
@MainActor
@Observable
final class CaptureToast {
    /// 当前的提示。
    private(set) var message: String?
    @ObservationIgnored private var dismissal: Task<Void, Never>?

    /// 显示一条提示（替换正在显示的）。
    func show(_ text: String) {
        message = text
        dismissal?.cancel()
        dismissal = Task { [weak self] in
            try? await Task.sleep(for: .seconds(2.5))
            guard !Task.isCancelled else { return }
            self?.message = nil
        }
    }
}
