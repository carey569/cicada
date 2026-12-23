import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Observation
import SwiftUI

/// 提醒详情页的状态与操作（和网页版 `ReminderDetailPage`、`ReminderDetailView` 一致）。
@MainActor
@Observable
final class ReminderDetailModel: ReminderEventObserver {
    enum Phase: Equatable {
        case loading
        case loaded
        case failed(message: String, isNotFound: Bool)
    }

    let reminderId: String

    private(set) var phase: Phase = .loading
    private(set) var detail: ReminderDetail?
    private(set) var isBusy = false
    var toast: String?
    var errorMessage: String?

    @ObservationIgnored private let gateway: any RemindersGateway
    @ObservationIgnored private var isRefreshing = false
    @ObservationIgnored private var didObserve = false

    init(reminderId: String, gateway: any RemindersGateway = AppEnvironment.reminders) {
        self.reminderId = reminderId
        self.gateway = gateway
    }

    var reminder: ReminderItem? { detail?.reminder }

    func load() async {
        if !didObserve {
            didObserve = true
            ReminderEvents.shared.observe(self)
        }
        guard detail == nil else {
            await refresh()
            return
        }
        phase = .loading
        do {
            detail = try await gateway.reminder(id: reminderId)
            phase = .loaded
        } catch {
            guard ErrorMessages.shouldPresent(error) else { return }
            let code = (error as? APIError)?.code
            phase = .failed(
                message: ErrorMessages.message(for: error),
                isNotFound: code == "REMINDER_NOT_FOUND" || code == APIErrorCode.notFound
            )
        }
    }

    func retryLoading() {
        Task { await load() }
    }

    func refresh() async {
        guard !isRefreshing, detail != nil else { return }
        isRefreshing = true
        defer { isRefreshing = false }
        guard let fresh = try? await gateway.reminder(id: reminderId) else { return }
        detail = fresh
    }

    func applyUpdated(_ item: ReminderItem) {
        detail = ReminderDetail(reminder: item, fires: detail?.fires ?? [])
        Task { await refresh() }
    }

    func complete() {
        guard !isBusy, let reminder else { return }
        isBusy = true
        Task {
            defer { isBusy = false }
            do {
                let updated = try await gateway.complete(id: reminderId)
                detail = ReminderDetail(reminder: updated, fires: detail?.fires ?? [])
                toast = "已完成"
                ReminderEvents.shared.post(.changed(sourceRecordId: reminder.sourceRecordId))
                await refresh()
            } catch {
                present(error)
            }
        }
    }

    func snooze(_ choice: SnoozeChoice) async -> Bool {
        guard !isBusy, let reminder else { return false }
        isBusy = true
        defer { isBusy = false }
        do {
            let updated = try await gateway.snooze(id: reminderId, choice: choice)
            detail = ReminderDetail(reminder: updated, fires: detail?.fires ?? [])
            toast = "已推迟"
            ReminderEvents.shared.post(.changed(sourceRecordId: reminder.sourceRecordId))
            await refresh()
            return true
        } catch {
            present(error)
            return false
        }
    }

    func delete() async -> Bool {
        guard !isBusy, let reminder else { return false }
        isBusy = true
        defer { isBusy = false }
        do {
            try await gateway.cancel(id: reminderId)
            ReminderEvents.shared.post(.changed(sourceRecordId: reminder.sourceRecordId))
            return true
        } catch {
            present(error)
            return false
        }
    }

    func handle(_ event: ReminderEvent) {
        guard detail != nil else { return }
        Task { await refresh() }
    }

    private func present(_ error: any Error) {
        guard ErrorMessages.shouldPresent(error) else { return }
        errorMessage = ErrorMessages.message(for: error)
    }
}

/// 提醒详情页（也是点击本地通知后跳到的页面）。
struct ReminderDetailView: View {
    let reminderId: String

    @Environment(\.dismiss) private var dismiss
    @Environment(\.timeZone) private var fallbackTimeZone
    @State private var model: ReminderDetailModel
    @State private var showingSnooze = false
    @State private var showingEdit = false
    @State private var confirmingDelete = false

    init(reminderId: String) {
        self.reminderId = reminderId
        _model = State(initialValue: ReminderDetailModel(reminderId: reminderId))
    }

    var body: some View {
        content
            .navigationTitle("提醒详情")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if let reminder = model.reminder, reminder.isOpen {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button("编辑") { showingEdit = true }
                            .disabled(model.isBusy)
                    }
                }
            }
            .confirmationDialog(
                "删除这个提醒？",
                isPresented: $confirmingDelete,
                titleVisibility: .visible
            ) {
                Button("删除", role: .destructive) {
                    Task {
                        if await model.delete() {
                            dismiss()
                        }
                    }
                }
            } message: {
                if model.reminder?.rrule != nil {
                    Text("整个重复系列都会结束。")
                }
            }
            .sheet(isPresented: $showingSnooze) {
                if let reminder = model.reminder {
                    SnoozeReminderSheet(
                        reminder: reminder,
                        fallbackTimeZone: fallbackTimeZone,
                        isBusy: model.isBusy
                    ) { choice in
                        await model.snooze(choice)
                    }
                }
            }
            .sheet(isPresented: $showingEdit) {
                if let reminder = model.reminder {
                    ReminderEditorSheet(existing: reminder) { updated in
                        model.applyUpdated(updated)
                        model.toast = "提醒已保存"
                    }
                }
            }
            .task { await model.load() }
            .errorAlert($model.errorMessage)
            .libraryToast($model.toast)
    }

    @ViewBuilder
    private var content: some View {
        switch model.phase {
        case .loading:
            ProgressView()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let message, let isNotFound):
            ContentUnavailableView {
                Label(isNotFound ? "找不到这个提醒" : "加载失败", systemImage: "exclamationmark.triangle")
            } description: {
                Text(message)
            } actions: {
                if isNotFound {
                    Button("返回") { dismiss() }
                } else {
                    Button("重试") { model.retryLoading() }
                }
            }
        case .loaded:
            if let reminder = model.reminder {
                detailList(reminder)
            }
        }
    }

    private func detailList(_ reminder: ReminderItem) -> some View {
        let tz = reminder.resolvedTimeZone(fallback: fallbackTimeZone)
        return List {
            Section {
                Text(reminder.title)
                    .font(.title3.bold())
                    .textSelection(.enabled)
                    .padding(.vertical, 4)

                LabeledContent("状态", value: reminder.status.statusLabel)
                LabeledContent("时间", value: DisplayDate.dateTime(reminder.displayTime, in: tz))

                if let snoozeUntil = reminder.snoozeUntil {
                    LabeledContent("推迟到", value: DisplayDate.dateTime(snoozeUntil, in: tz))
                }

                if let advanceLabel = reminder.advanceLabel, !advanceLabel.isEmpty {
                    let value: String =
                        if let nextNoticeAt = reminder.nextNoticeAt {
                            "\(advanceLabel)（下一次 \(DisplayDate.dateTime(nextNoticeAt, in: tz))）"
                        } else {
                            advanceLabel
                        }
                    LabeledContent("提前提醒", value: value)
                }

                if let recurrence = reminder.recurrenceText(fallbackTimeZone: tz) {
                    LabeledContent("重复", value: recurrence)
                }

                if let recordId = reminder.sourceRecordId {
                    NavigationLink {
                        RecordDetailView(recordId: recordId)
                    } label: {
                        LabeledContent("来源", value: "来自记录 #\(recordId)")
                    }
                } else {
                    LabeledContent("来源", value: reminder.sourceLabel)
                }
            }

            if let note = reminder.note, !note.isEmpty {
                Section("备注") {
                    Text(note)
                        .textSelection(.enabled)
                }
            }

            if reminder.isOpen {
                Section {
                    Button {
                        model.complete()
                    } label: {
                        Label("完成", systemImage: "checkmark.circle.fill")
                            .fontWeight(.semibold)
                    }
                    .disabled(model.isBusy)

                    if reminder.canSnooze() {
                        Button {
                            showingSnooze = true
                        } label: {
                            Label("推迟", systemImage: "clock")
                        }
                        .disabled(model.isBusy)
                    }

                    Button {
                        showingEdit = true
                    } label: {
                        Label("编辑", systemImage: "pencil")
                    }
                    .disabled(model.isBusy)

                    Button(role: .destructive) {
                        confirmingDelete = true
                    } label: {
                        Label("删除提醒", systemImage: "trash")
                    }
                    .disabled(model.isBusy)
                }
            }
        }
        .listStyle(.insetGrouped)
        .refreshable { await model.refresh() }
    }
}
