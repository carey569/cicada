import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 「记」页面状态：近期时间线、文字/链接/文件录入、提醒建议采纳/撤销与自动轮询加工状态。
@MainActor
@Observable
final class MacCaptureModel {
    private(set) var items: [RecordItem] = []
    private(set) var isLoading = false
    private(set) var isLoadingMore = false
    private(set) var hasMore = false
    private(set) var isSending = false
    private(set) var uploadProgressText: String?
    private(set) var errorMessage: String?
    private(set) var toastMessage: String?

    var draftText: String = ""
    var stagedAttachments: [MacStagedAttachment] = []

    @ObservationIgnored private var currentPage = 1
    @ObservationIgnored private var pollTask: Task<Void, Never>?
    @ObservationIgnored private let env: MacAppEnvironment

    init(env: MacAppEnvironment) {
        self.env = env
    }

    var canSubmit: Bool {
        !isSending
            && (!draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !stagedAttachments.isEmpty)
    }

    var groupedByDay: [(key: String, title: String, items: [RecordItem])] {
        let tz = env.session.timeZone
        let now = Date()
        var buckets: [(key: String, title: String, items: [RecordItem])] = []
        var indexByKey: [String: Int] = [:]
        for item in items {
            let key = DisplayDate.dayKey(item.capturedAt, in: tz)
            if let idx = indexByKey[key] {
                buckets[idx].items.append(item)
            } else {
                indexByKey[key] = buckets.count
                buckets.append((key, DisplayDate.dayHeader(item.capturedAt, now: now, in: tz), [item]))
            }
        }
        return buckets
    }

    func loadInitial() async {
        guard env.session.isSignedIn, !isLoading else { return }
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }
        do {
            let page = try await env.records.records(RecordQuery(page: 1, pageSize: 30))
            items = page.items
            currentPage = 1
            hasMore = page.hasMore
            schedulePollIfNeeded()
        } catch is CancellationError {
            return
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func loadMore() async {
        guard hasMore, !isLoadingMore, !isLoading else { return }
        isLoadingMore = true
        defer { isLoadingMore = false }
        do {
            let nextPage = currentPage + 1
            let page = try await env.records.records(RecordQuery(page: nextPage, pageSize: 30))
            let existing = Set(items.map(\.id))
            let appended = page.items.filter { !existing.contains($0.id) }
            items.append(contentsOf: appended)
            currentPage = nextPage
            hasMore = page.hasMore
        } catch is CancellationError {
            return
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func addAttachments(_ newItems: [MacStagedAttachment], notices: [String] = []) {
        let remaining = max(0, CaptureLimits.maxBatchFiles - stagedAttachments.count)
        let toAdd = Array(newItems.prefix(remaining))
        stagedAttachments.append(contentsOf: toAdd)
        if !notices.isEmpty {
            showToast(notices.joined(separator: "；"))
        } else if newItems.count > remaining {
            showToast("一次最多附带 \(CaptureLimits.maxBatchFiles) 个文件")
        }
    }

    func removeAttachment(id: String) {
        if let idx = stagedAttachments.firstIndex(where: { $0.id == id }) {
            let removed = stagedAttachments.remove(at: idx)
            removed.cleanupIfTemporary()
        }
    }

    func clearAttachments() {
        for item in stagedAttachments {
            item.cleanupIfTemporary()
        }
        stagedAttachments.removeAll()
    }

    /// 发送当前文字或附件（成功返回 true）。
    @discardableResult
    func submit() async -> Bool {
        guard canSubmit else { return false }
        isSending = true
        errorMessage = nil
        uploadProgressText = nil
        defer {
            isSending = false
            uploadProgressText = nil
        }

        let trimmed = draftText.trimmingCharacters(in: .whitespacesAndNewlines)
        let attachments = stagedAttachments
        let now = Date()

        do {
            if attachments.isEmpty {
                uploadProgressText = "正在保存…"
                let created = try await env.textCapture.send(
                    text: trimmed,
                    capturedAt: now,
                    idempotencyKey: UUID().uuidString
                )
                prepend(created)
                draftText = ""
                showToast("已记下")
            } else {
                var createdList: [RecordItem] = []
                for (index, attachment) in attachments.enumerated() {
                    uploadProgressText =
                        attachments.count == 1
                        ? "正在上传 \(attachment.fileName)…"
                        : "正在上传 \(index + 1)/\(attachments.count)：\(attachment.fileName)"
                    let caption = (index == 0 && !trimmed.isEmpty) ? trimmed : nil
                    let upload = ShareFileUpload(
                        fileURL: attachment.fileURL,
                        fileName: attachment.fileName,
                        mimeType: attachment.mimeType,
                        caption: caption,
                        capturedAt: now,
                        takenAt: nil,
                        idempotencyKey: UUID().uuidString
                    )
                    let created = try await env.fileCapture.send(upload)
                    createdList.append(created)
                }
                for item in createdList.reversed() {
                    prepend(item)
                }
                draftText = ""
                clearAttachments()
                showToast(createdList.count == 1 ? "已上传" : "已上传 \(createdList.count) 个文件")
            }
            schedulePollIfNeeded()
            Task { await env.notifications.sync(askingPermission: false) }
            return true
        } catch is CancellationError {
            return false
        } catch {
            errorMessage = MacErrorText.message(for: error)
            return false
        }
    }

    func retry(recordId: String) async {
        do {
            let updated = try await env.records.retry(recordId: recordId)
            replace(updated)
            schedulePollIfNeeded()
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func acceptSuggestion(recordId: String, suggestionId: String) async {
        do {
            let updated = try await env.records.acceptSuggestion(recordId: recordId, suggestionId: suggestionId)
            replace(updated)
            showToast("已设为提醒")
            env.remindersRefreshTick += 1
            Task {
                await env.notifications.sync(askingPermission: false)
                await env.refreshMenuBarReminders()
            }
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func undoReminder(recordId: String, reminderId: String) async {
        do {
            try await env.reminderUndo.undo(reminderId: reminderId)
            if let detail = try? await env.records.record(id: recordId) {
                replace(detail.record)
            }
            showToast("已撤销提醒")
            env.remindersRefreshTick += 1
            Task {
                await env.notifications.sync(askingPermission: false)
                await env.refreshMenuBarReminders()
            }
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func deleteRecord(id: String) async {
        do {
            _ = try await env.records.delete(recordId: id)
            items.removeAll { $0.id == id }
            showToast("已删除")
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    // MARK: - 内部

    private func prepend(_ item: RecordItem) {
        items.removeAll { $0.id == item.id }
        items.insert(item, at: 0)
    }

    private func replace(_ item: RecordItem) {
        if let idx = items.firstIndex(where: { $0.id == item.id }) {
            items[idx] = item
        }
    }

    private func showToast(_ text: String) {
        toastMessage = text
        Task {
            try? await Task.sleep(for: .seconds(2.5))
            if toastMessage == text {
                toastMessage = nil
            }
        }
    }

    private func schedulePollIfNeeded() {
        pollTask?.cancel()
        guard items.contains(where: \.isProcessing) else { return }
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(3))
                guard !Task.isCancelled, let self else { break }
                guard self.items.contains(where: \.isProcessing) else { break }
                if let page = try? await self.env.records.records(RecordQuery(page: 1, pageSize: 30)) {
                    var byId = Dictionary(uniqueKeysWithValues: page.items.map { ($0.id, $0) })
                    var merged: [RecordItem] = page.items
                    for old in self.items where byId.removeValue(forKey: old.id) == nil {
                        merged.append(old)
                    }
                    self.items = merged
                    if !merged.contains(where: \.isProcessing) {
                        await self.env.notifications.sync(askingPermission: false)
                        await self.env.refreshMenuBarReminders()
                        break
                    }
                }
            }
        }
    }
}
