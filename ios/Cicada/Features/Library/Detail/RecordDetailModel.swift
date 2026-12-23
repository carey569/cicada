import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 记录详情页的状态和操作（和网页版 `RecordDetailPage`、`RecordDetailBody` 一致）。
@MainActor
@Observable
final class RecordDetailModel: LibraryEventObserver, ReminderEventObserver {
    /// 加载状态。
    enum Phase: Equatable {
        /// 第一次加载中。
        case loading
        /// 加载好了。
        case loaded
        /// 加载失败；`isNotFound` 时不给「重试」。
        case failed(message: String, isNotFound: Bool)
    }

    let recordId: String

    private(set) var phase: Phase = .loading
    private(set) var detail: RecordDetail?
    private(set) var isLoadingMoreContent = false
    private(set) var isSaving = false
    private(set) var isRetrying = false
    private(set) var acceptingSuggestionId: String?
    private(set) var isDeleting = false
    /// 正文展开了（超过 1500 字或 30 行时默认折叠）。
    var isTextExpanded = false
    /// 底部短提示。
    var toast: String?
    /// 出错的提示框。
    var errorMessage: String?

    @ObservationIgnored private let records: any RecordsGateway
    @ObservationIgnored private var isRefreshing = false
    @ObservationIgnored private var didObserve = false

    init(recordId: String, records: any RecordsGateway) {
        self.recordId = recordId
        self.records = records
    }

    /// 记录本身。
    var record: RecordItem? { detail?.record }

    /// 识别中（页面可见时每 3 秒刷新）。
    var isProcessing: Bool { detail?.record.isProcessing ?? false }

    /// 原文：取到的正文，没有时用记录的原文（和网页版一致）。
    var text: String {
        guard let detail else { return "" }
        return detail.content.text.isEmpty ? detail.record.rawText : detail.content.text
    }

    /// 后面还有没取到的正文。
    var hasMoreContent: Bool { detail?.content.hasMore ?? false }

    // MARK: - 加载

    /// 第一次出现时加载；已经有内容时安静地刷新。
    func load() async {
        if !didObserve {
            didObserve = true
            LibraryEvents.shared.observe(self)
            ReminderEvents.shared.observe(self)
        }
        guard detail == nil else {
            await refresh()
            return
        }
        phase = .loading
        do {
            detail = try await records.record(id: recordId)
            phase = .loaded
        } catch {
            guard ErrorMessages.shouldPresent(error) else { return }
            let code = (error as? APIError)?.code
            phase = .failed(
                message: ErrorMessages.message(for: error),
                isNotFound: code == "RECORD_NOT_FOUND" || code == APIErrorCode.notFound
            )
        }
    }

    /// 第一次加载失败后重试。
    func retryLoading() {
        Task { await load() }
    }

    /// 安静地刷新（识别中的定时刷新、别处改了相册）；失败时不提示。已经「加载更多」过的正文保留。
    func refresh() async {
        guard !isRefreshing, detail != nil else { return }
        isRefreshing = true
        defer { isRefreshing = false }
        guard let fresh = try? await records.record(id: recordId), let old = detail else { return }
        if let freshNext = fresh.content.nextOffset, old.content.totalCount == fresh.content.totalCount,
            old.content.offset == fresh.content.offset, (old.content.nextOffset ?? .max) > freshNext
        {
            detail = RecordDetail(record: fresh.record, content: old.content, extras: fresh.extras)
        } else {
            detail = fresh
        }
    }

    /// 加载更多正文（服务器一次最多给 2 万字）。
    func loadMoreContent() {
        guard let next = detail?.content.nextOffset, !isLoadingMoreContent else { return }
        isLoadingMoreContent = true
        Task {
            defer { isLoadingMoreContent = false }
            do {
                let more = try await records.record(id: recordId, contentOffset: next)
                guard let current = detail, current.content.nextOffset == next else { return }
                detail = current.appendingContent(more.content)
            } catch {
                present(error)
            }
        }
    }

    // MARK: - 修改

    /// 改标题（最多 200 字）；空的、没变的不保存。
    func saveTitle(_ draft: String) {
        guard let record,
            let title = TextLimit.titleToSave(draft, current: record.displayTitle, limit: TextLimit.recordTitle)
        else { return }
        save(title: title, tags: nil)
    }

    /// 检查标签输入，有问题时返回提示（编辑页据此不关闭）。
    func validateTags(_ input: String) -> String? {
        RecordTagInput.validationMessage(RecordTagInput.parse(input))
    }

    /// 改标签（按空格、逗号、顿号拆分，去掉 #，最多 10 个）。
    func saveTags(_ input: String) {
        guard let record else { return }
        let tags = RecordTagInput.parse(input)
        guard RecordTagInput.validationMessage(tags) == nil, tags != record.tags else { return }
        save(title: nil, tags: tags)
    }

    /// 失败后重试（或带可重试警告的重新处理）。
    func retryProcessing() {
        guard !isRetrying else { return }
        isRetrying = true
        Task {
            defer { isRetrying = false }
            do {
                apply(try await records.retry(recordId: recordId))
                toast = "已重新开始处理"
            } catch {
                present(error)
            }
        }
    }

    /// 把识别出的建议设为提醒。
    func accept(_ suggestion: ReminderSuggestion) {
        guard acceptingSuggestionId == nil else { return }
        acceptingSuggestionId = suggestion.id
        Task {
            defer { acceptingSuggestionId = nil }
            do {
                apply(try await records.acceptSuggestion(recordId: recordId, suggestionId: suggestion.id))
                toast = "提醒已创建"
                ReminderEvents.shared.post(.changed(sourceRecordId: recordId))
            } catch {
                present(error)
            }
        }
    }

    /// 删除。成功时返回结果（一并取消、保留了几个提醒），失败时提示并返回 nil。
    func delete() async -> RecordDeletion? {
        guard !isDeleting else { return nil }
        isDeleting = true
        defer { isDeleting = false }
        do {
            let result = try await records.delete(recordId: recordId)
            LibraryEvents.shared.post(.recordDeleted(id: recordId))
            if result.remindersCancelled > 0 {
                ReminderEvents.shared.post(.changed(sourceRecordId: recordId))
            }
            return result
        } catch {
            present(error)
            return nil
        }
    }

    /// 删除结果的说明；没涉及提醒时为 nil（直接返回，不用再提示）。
    static func deletionMessage(_ result: RecordDeletion) -> String? {
        var parts: [String] = []
        if result.remindersCancelled > 0 {
            parts.append("同时取消了 \(result.remindersCancelled) 个还没响的提醒。")
        }
        if result.remindersKept > 0 {
            parts.append("保留了 \(result.remindersKept) 个已经响过或已完成的提醒。")
        }
        return parts.isEmpty ? nil : parts.joined(separator: "\n")
    }

    // MARK: - LibraryEventObserver

    func handle(_ event: LibraryEvent) {
        switch event {
        case .recordUpdated(let item):
            guard item.id == recordId, let detail, detail.record != item else { return }
            self.detail = RecordDetail(record: item, content: detail.content, extras: detail.extras)
        case .recordDeleted:
            return
        case .albumsChanged, .albumRemoved:
            // 相册改名、移出、解散后，头部的「相册：xxx」跟着变。
            guard record?.album != nil else { return }
            Task { await refresh() }
        }
    }

    // MARK: - ReminderEventObserver

    func handle(_ event: ReminderEvent) {
        switch event {
        case .changed(let sourceRecordId):
            guard let record else { return }
            if sourceRecordId == recordId || (sourceRecordId == nil && !record.reminders.isEmpty) {
                Task { await refresh() }
            }
        }
    }

    // MARK: - 内部

    private func save(title: String?, tags: [String]?) {
        isSaving = true
        Task {
            defer { isSaving = false }
            do {
                apply(try await records.update(recordId: recordId, title: title, tags: tags))
            } catch {
                present(error)
            }
        }
    }

    /// 接口返回的新记录换进详情（正文不变），并通知列表。
    private func apply(_ item: RecordItem) {
        guard let detail else { return }
        self.detail = RecordDetail(record: item, content: detail.content, extras: detail.extras)
        LibraryEvents.shared.post(.recordUpdated(item))
    }

    private func present(_ error: any Error) {
        guard ErrorMessages.shouldPresent(error) else { return }
        errorMessage = ErrorMessages.message(for: error)
    }
}
