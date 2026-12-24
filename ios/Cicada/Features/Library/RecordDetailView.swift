import CicadaAdapters
import CicadaDomain
import SwiftUI

/// 推到记录详情页的导航值。
///
/// 「记」的时间线和「库」的列表都推到这个页面：在 `NavigationStack` 里
/// `navigationDestination(for: RecordRoute.self) { RecordDetailView(recordId: $0.recordId) }`。
struct RecordRoute: Hashable {
    let recordId: String
}

/// 一条记录的详情页：标题、标签可以改；失败原因、警告和重试；摘要；按类型显示原文；
/// 由此创建的提醒和没采纳的建议；删除。
struct RecordDetailView: View {
    let recordId: String

    @State private var model: RecordDetailModel
    @State private var editingTitle = false
    @State private var editingTags = false
    @State private var confirmingDelete = false
    @State private var deletionMessage: String?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.timeZone) private var timeZone
    @Environment(\.scenePhase) private var scenePhase

    init(recordId: String) {
        self.recordId = recordId
        _model = State(initialValue: RecordDetailModel(recordId: recordId, records: AppEnvironment.shared.records))
    }

    var body: some View {
        content
            .navigationTitle("记录")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if model.detail != nil {
                    ToolbarItem(placement: .topBarTrailing) {
                        Menu {
                            Button {
                                ChatFeature.shared.askAboutRecord(id: recordId)
                            } label: {
                                Label("就这条记录提问", systemImage: "bubble.left.and.bubble.right")
                            }
                            Divider()
                            Button(role: .destructive) {
                                confirmingDelete = true
                            } label: {
                                Label("删除这条记录", systemImage: "trash")
                            }
                        } label: {
                            Label("更多操作", systemImage: "ellipsis")
                        }
                        .disabled(model.isDeleting)
                    }
                }
            }
            .confirmationDialog("删除这条记录？", isPresented: $confirmingDelete, titleVisibility: .visible) {
                Button("删除", role: .destructive) { delete() }
            } message: {
                Text("由它识别出、还没触发的提醒会一并取消。")
            }
            .alert(
                "已删除",
                isPresented: Binding(get: { deletionMessage != nil }, set: { if !$0 { deletionMessage = nil } })
            ) {
                Button("好") { dismiss() }
            } message: {
                Text(deletionMessage ?? "")
            }
            .sheet(isPresented: $editingTitle) {
                LibraryTextEditSheet(
                    title: "改标题",
                    prompt: "标题",
                    initialText: model.record?.displayTitle ?? "",
                    limit: TextLimit.recordTitle,
                    onSave: { model.saveTitle($0) }
                )
            }
            .sheet(isPresented: $editingTags) {
                LibraryTextEditSheet(
                    title: "改标签",
                    prompt: "#工作 #会议",
                    initialText: RecordTagInput.editingText(model.record?.tags ?? []),
                    footer: "用空格或逗号分开，最多 \(RecordTagInput.maxCount) 个",
                    validate: { model.validateTags($0) },
                    onSave: { model.saveTags($0) }
                )
            }
            .task { await model.load() }
            .task(id: isPolling) {
                guard isPolling else { return }
                while !Task.isCancelled {
                    do {
                        try await Task.sleep(for: .seconds(3))
                    } catch {
                        return
                    }
                    await model.refresh()
                }
            }
            .errorAlert($model.errorMessage)
            .libraryToast($model.toast)
    }

    /// 识别中且页面在前台时每 3 秒刷新（和网页版一致）。
    private var isPolling: Bool {
        model.isProcessing && scenePhase == .active
    }

    @ViewBuilder
    private var content: some View {
        switch model.phase {
        case .loading:
            ProgressView()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let message, let isNotFound):
            ContentUnavailableView {
                Label(isNotFound ? "找不到这条记录" : "加载失败", systemImage: "exclamationmark.triangle")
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
            if let detail = model.detail {
                detailList(detail)
            }
        }
    }

    private func detailList(_ detail: RecordDetail) -> some View {
        let record = detail.record
        return List {
            headerSection(record)
            noticeSection(record)
            if let summary = record.summary, !summary.isEmpty {
                Section("摘要") {
                    Text(summary)
                        .textSelection(.enabled)
                }
            }
            Section("原文") {
                RecordContentSection(detail: detail, model: model)
            }
            remindersSection(record)
            suggestionsSection(record)
            Section {
                Button {
                    ChatFeature.shared.askAboutRecord(id: record.id)
                } label: {
                    Label("就这条记录提问", systemImage: "bubble.left.and.bubble.right")
                }
            }
        }
        .listStyle(.insetGrouped)
    }

    // MARK: - 头部

    private func headerSection(_ record: RecordItem) -> some View {
        Section {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline) {
                    Text(record.displayTitle)
                        .font(.title3.bold())
                        .textSelection(.enabled)
                    Spacer(minLength: 8)
                    Button("编辑") { editingTitle = true }
                        .buttonStyle(.borderless)
                        .disabled(model.isSaving)
                        .accessibilityLabel("编辑标题")
                }
                Text(
                    "\(record.kind.label) · \(DisplayDate.dateTime(record.capturedAt, in: timeZone)) · \(record.status.label)"
                )
                .font(.subheadline)
                .foregroundStyle(.secondary)
                if let takenAt = record.takenAt {
                    Text("拍摄于 \(DisplayDate.dateTime(takenAt, in: timeZone))")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(.vertical, 4)
            if let album = record.album {
                NavigationLink {
                    AlbumDetailView(albumId: album.id)
                } label: {
                    Label("相册：\(album.title)", systemImage: "photo.on.rectangle.angled")
                }
            }
            HStack(alignment: .top) {
                if record.tags.isEmpty {
                    Text("没有标签")
                        .foregroundStyle(.secondary)
                } else {
                    LibraryFlowLayout {
                        ForEach(record.tags, id: \.self) { tag in
                            Text("#\(tag)")
                                .font(.subheadline)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .foregroundStyle(.tint)
                                .background(.tint.opacity(0.12), in: .capsule)
                        }
                    }
                }
                Spacer(minLength: 8)
                Button("编辑") { editingTags = true }
                    .buttonStyle(.borderless)
                    .disabled(model.isSaving)
                    .accessibilityLabel("编辑标签")
            }
        }
    }

    // MARK: - 失败、警告、重试

    @ViewBuilder
    private func noticeSection(_ record: RecordItem) -> some View {
        let failure = record.failureText(messages: ErrorMessages.table)
        let warnings = record.warningTexts
        if failure != nil || !warnings.isEmpty || record.isRetryable {
            Section {
                if let failure {
                    Label(failure, systemImage: "xmark.octagon")
                        .foregroundStyle(.red)
                }
                ForEach(Array(warnings.enumerated()), id: \.offset) { _, warning in
                    Label(warning, systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.orange)
                }
                if record.isRetryable {
                    Button {
                        model.retryProcessing()
                    } label: {
                        HStack {
                            Label("重试", systemImage: "arrow.clockwise")
                            if model.isRetrying {
                                Spacer()
                                ProgressView()
                            }
                        }
                    }
                    .disabled(model.isRetrying)
                }
            }
            .font(.subheadline)
        }
    }

    // MARK: - 提醒

    @ViewBuilder
    private func remindersSection(_ record: RecordItem) -> some View {
        if !record.reminders.isEmpty {
            Section("由此创建的提醒") {
                ForEach(record.reminders) { reminder in
                    NavigationLink {
                        ReminderDetailView(reminderId: reminder.id)
                    } label: {
                        HStack(spacing: 10) {
                            Image(systemName: "bell")
                                .foregroundStyle(.secondary)
                            Text(reminder.title)
                                .strikethrough(reminder.isCancelled)
                            Spacer(minLength: 8)
                            Text(DisplayDate.shortDateTime(reminder.displayTime, in: timeZone))
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }
                        .opacity(reminder.isCancelled ? 0.6 : 1)
                    }
                    .accessibilityHint(reminder.isCancelled ? "已取消，点按查看详情" : "点按查看提醒详情")
                }
            }
        }
    }

    @ViewBuilder
    private func suggestionsSection(_ record: RecordItem) -> some View {
        let pending = record.pendingSuggestions
        if !pending.isEmpty {
            Section("识别出的提醒建议") {
                ForEach(pending) { suggestion in
                    HStack(spacing: 10) {
                        Image(systemName: "clock")
                            .foregroundStyle(.secondary)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(suggestion.title)
                            Text(DisplayDate.shortDateTime(suggestion.displayTime, in: timeZone))
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 8)
                        if model.acceptingSuggestionId == suggestion.id {
                            ProgressView()
                        } else {
                            Button("设为提醒") { model.accept(suggestion) }
                                .buttonStyle(.borderless)
                                .disabled(model.acceptingSuggestionId != nil)
                        }
                    }
                }
            }
        }
    }

    // MARK: - 删除

    private func delete() {
        Task {
            guard let result = await model.delete() else { return }
            if let message = RecordDetailModel.deletionMessage(result) {
                deletionMessage = message
            } else {
                dismiss()
            }
        }
    }
}
