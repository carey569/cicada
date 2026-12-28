import AppKit
import CicadaDomain
import SwiftUI
import UniformTypeIdentifiers

/// 「记」桌面端主视图：支持文字/链接、拖拽文件与图片、⌘V 粘贴截图与文件，以及时间线回看。
struct MacCaptureView: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var model: MacCaptureModel?
    @State private var isDropTargeted = false
    @State private var isFileImporterPresented = false

    var body: some View {
        Group {
            if let model {
                content(model)
            } else {
                ProgressView()
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .task {
            if model == nil {
                let created = MacCaptureModel(env: env)
                model = created
                await created.loadInitial()
            }
        }
        .onChange(of: env.captureRefreshTick) {
            Task { await model?.loadInitial() }
        }
    }

    @ViewBuilder
    private func content(_ model: MacCaptureModel) -> some View {
        timelineList(model)
            .safeAreaInset(edge: .top, spacing: 0) {
                composerCard(model)
                    .padding(.horizontal, 24)
                    .padding(.top, 16)
                    .padding(.bottom, 10)
            }
            .background(Color(nsColor: .windowBackgroundColor))
            .overlay {
                if isDropTargeted {
                    RoundedRectangle(cornerRadius: 18, style: .continuous)
                        .strokeBorder(MacTheme.accent, style: StrokeStyle(lineWidth: 2.5, dash: [8, 6]))
                        .background(MacTheme.accent.opacity(0.08), in: .rect(cornerRadius: 18, style: .continuous))
                        .overlay {
                            VStack(spacing: 8) {
                                Image(systemName: "arrow.down.doc.fill")
                                    .font(.system(size: 36))
                                    .foregroundStyle(MacTheme.accent)
                                Text("松开即可添加到记录（支持图片、PDF、音频、文档）")
                                    .font(.headline)
                                    .foregroundStyle(MacTheme.accent)
                            }
                            .padding(24)
                            .glassEffect(
                                .regular.tint(MacTheme.accent.opacity(0.14)),
                                in: .rect(cornerRadius: 20, style: .continuous)
                            )
                        }
                        .padding(14)
                        .allowsHitTesting(false)
                }
            }
            .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in
                handleDroppedProviders(providers, model: model)
            }
            .fileImporter(
                isPresented: $isFileImporterPresented,
                allowedContentTypes: [.image, .audio, .pdf, .plainText, .item],
                allowsMultipleSelection: true
            ) { result in
                if case .success(let urls) = result {
                    let staged = MacAttachmentHelper.stage(urls: urls)
                    model.addAttachments(staged.attachments, notices: staged.notices)
                }
            }
            .toolbar {
                ToolbarItemGroup(placement: .primaryAction) {
                    Button {
                        pasteFromClipboard(model: model)
                    } label: {
                        Label("粘贴截图/文件", systemImage: "doc.on.clipboard")
                    }
                    .help("从剪贴板粘贴图片或文件")

                    Button {
                        isFileImporterPresented = true
                    } label: {
                        Label("添加文件", systemImage: "paperclip")
                    }
                    .help("选择图片、音频或文档")

                    Button {
                        Task { await model.loadInitial() }
                    } label: {
                        Label("刷新", systemImage: "arrow.clockwise")
                    }
                    .keyboardShortcut("r", modifiers: .command)
                }
            }
    }

    @ViewBuilder
    private func composerCard(_ model: MacCaptureModel) -> some View {
        @Bindable var bindable = model
        VStack(alignment: .leading, spacing: 10) {
            ZStack(alignment: .topLeading) {
                if model.draftText.isEmpty {
                    Text("随手记下一句话、一条链接，或直接拖入文件 / ⌘V 粘贴截图…")
                        .font(.body)
                        .foregroundStyle(.tertiary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 6)
                        .allowsHitTesting(false)
                }
                TextEditor(text: $bindable.draftText)
                    .font(.body)
                    .scrollContentBackground(.hidden)
                    .frame(minHeight: 72, maxHeight: 150)
                    .onKeyPress(keys: [.return]) { press in
                        if press.modifiers.contains(.command) {
                            Task { await model.submit() }
                            return .handled
                        }
                        return .ignored
                    }
            }

            if CaptureLink.isSingleLink(model.draftText) && model.stagedAttachments.isEmpty {
                Label("将作为链接保存并自动抓取网页摘要", systemImage: "link")
                    .font(.caption)
                    .foregroundStyle(.blue)
            }

            if !model.stagedAttachments.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 10) {
                        ForEach(model.stagedAttachments) { item in
                            attachmentChip(item, model: model)
                        }
                    }
                    .padding(.vertical, 2)
                }
            }

            HStack(spacing: 10) {
                Button {
                    isFileImporterPresented = true
                } label: {
                    Label("文件", systemImage: "paperclip")
                        .font(.subheadline)
                }
                .buttonStyle(.glass)
                .controlSize(.small)

                Button {
                    pasteFromClipboard(model: model)
                } label: {
                    Label("粘贴剪贴板", systemImage: "doc.on.clipboard")
                        .font(.subheadline)
                }
                .buttonStyle(.glass)
                .controlSize(.small)
                .keyboardShortcut("v", modifiers: [.command, .shift])

                if let progress = model.uploadProgressText {
                    ProgressView()
                        .controlSize(.small)
                    Text(progress)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else if let toast = model.toastMessage {
                    Label(toast, systemImage: "checkmark.circle.fill")
                        .font(.caption)
                        .foregroundStyle(MacTheme.accent)
                } else if let error = model.errorMessage {
                    Label(error, systemImage: "exclamationmark.triangle.fill")
                        .font(.caption)
                        .foregroundStyle(.red)
                        .lineLimit(1)
                }

                Spacer()

                Text("⌘↩ 发送")
                    .font(.caption)
                    .foregroundStyle(.tertiary)

                Button {
                    Task { await model.submit() }
                } label: {
                    Label("记下来", systemImage: "arrow.up")
                }
                .buttonStyle(.glassProminent)
                .tint(MacTheme.accent)
                .disabled(!model.canSubmit)
            }
        }
        .padding(16)
        .glassEffect(.regular.interactive(), in: .rect(cornerRadius: 20, style: .continuous))
    }

    private func attachmentChip(_ item: MacStagedAttachment, model: MacCaptureModel) -> some View {
        HStack(spacing: 8) {
            if let nsImage = item.previewImage() {
                Image(nsImage: nsImage)
                    .resizable()
                    .aspectRatio(contentMode: .fill)
                    .frame(width: 34, height: 34)
                    .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
            } else {
                MacIconBadge(systemName: "doc.fill", color: .orange, size: 32, cornerRadius: 6)
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(item.fileName)
                    .font(.caption.weight(.medium))
                    .lineLimit(1)
                    .frame(maxWidth: 160, alignment: .leading)
                Text(ByteCountText.format(item.byteCount))
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
            Button {
                model.removeAttachment(id: item.id)
            } label: {
                Image(systemName: "xmark.circle.fill")
                    .foregroundStyle(.secondary)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .glassEffect(.regular.interactive(), in: .rect(cornerRadius: 12, style: .continuous))
    }

    @ViewBuilder
    private func timelineList(_ model: MacCaptureModel) -> some View {
        if model.isLoading && model.items.isEmpty {
            VStack(spacing: 10) {
                ProgressView()
                Text("加载记录中…")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if model.items.isEmpty {
            ContentUnavailableView(
                "还没有记录",
                systemImage: "square.and.pencil",
                description: Text("在上方输入文字、粘贴截图，或拖入任意文件开始记录；按 \(env.hotkey.preset.shortBadge) 随时快速记下。")
            )
        } else {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 18) {
                    ForEach(model.groupedByDay, id: \.key) { group in
                        VStack(alignment: .leading, spacing: 8) {
                            Text(group.title)
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(.secondary)
                                .padding(.horizontal, 4)

                            VStack(spacing: 8) {
                                ForEach(group.items) { record in
                                    captureRow(record, model: model)
                                }
                            }
                        }
                    }

                    if model.hasMore {
                        HStack {
                            Spacer()
                            Button {
                                Task { await model.loadMore() }
                            } label: {
                                if model.isLoadingMore {
                                    ProgressView().controlSize(.small)
                                } else {
                                    Text("加载更多")
                                }
                            }
                            .buttonStyle(.glass)
                            Spacer()
                        }
                        .padding(.vertical, 8)
                    }
                }
                .padding(.horizontal, 24)
                .padding(.vertical, 16)
            }
            .scrollEdgeEffectStyle(.soft, for: [.top, .bottom])
        }
    }

    private func captureRow(_ record: RecordItem, model: MacCaptureModel) -> some View {
        let tz = env.session.timeZone
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 12) {
                if record.kind == .image, let thumb = record.file?.thumbnailPath ?? record.file?.displayPath {
                    MacRemoteImage(path: thumb, contentMode: .fill, loader: env.imageLoader)
                        .frame(width: 48, height: 48)
                        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                } else {
                    MacIconBadge(
                        systemName: MacTheme.symbol(for: record.kind),
                        color: MacTheme.color(for: record.kind),
                        size: 34
                    )
                }

                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text(DisplayDate.time(record.capturedAt, in: tz))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Text("·")
                            .font(.caption)
                            .foregroundStyle(.tertiary)
                        Text(record.kind.label)
                            .font(.caption)
                            .foregroundStyle(MacTheme.color(for: record.kind))

                        if record.isProcessing {
                            ProgressView().controlSize(.mini)
                            Text(record.status.label)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        } else if record.status == .failed {
                            Text("处理失败")
                                .font(.caption)
                                .foregroundStyle(.red)
                        }

                        Spacer()
                    }

                    Text(record.displayTitle)
                        .font(.body.weight(.medium))
                        .lineLimit(2)

                    if let summary = record.summary, !summary.isEmpty, summary != record.displayTitle {
                        Text(summary)
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .lineLimit(2)
                    }

                    if !record.tags.isEmpty {
                        HStack(spacing: 6) {
                            ForEach(record.tags.prefix(6), id: \.self) { tag in
                                Text("#\(tag)")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(Color.primary.opacity(0.06), in: Capsule())
                            }
                        }
                    }
                }
            }
            .contentShape(Rectangle())
            .onTapGesture {
                env.openRecord(id: record.id)
            }

            // 关联提醒
            ForEach(record.reminders.filter { !$0.isCancelled }) { linked in
                HStack(spacing: 8) {
                    Image(systemName: "alarm.fill")
                        .foregroundStyle(.orange)
                    Text("已设提醒 \(DisplayDate.shortDateTime(linked.displayTime, in: tz)) · \(linked.title)")
                        .font(.caption)
                        .lineLimit(1)
                    Spacer()
                    if linked.isAutomatic {
                        Button("撤销") {
                            Task { await model.undoReminder(recordId: record.id, reminderId: linked.id) }
                        }
                        .buttonStyle(.borderless)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    }
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(Color.orange.opacity(0.09), in: RoundedRectangle(cornerRadius: 8))
            }

            // 待采纳的提醒建议
            ForEach(record.pendingSuggestions) { suggestion in
                HStack(spacing: 8) {
                    Image(systemName: "bell.badge")
                        .foregroundStyle(MacTheme.accent)
                    Text("建议提醒 \(DisplayDate.shortDateTime(suggestion.displayTime, in: tz)) · \(suggestion.title)")
                        .font(.caption)
                        .lineLimit(1)
                    Spacer()
                    Button("设为提醒") {
                        Task { await model.acceptSuggestion(recordId: record.id, suggestionId: suggestion.id) }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(MacTheme.accent)
                    .controlSize(.mini)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(MacTheme.accent.opacity(0.09), in: RoundedRectangle(cornerRadius: 8))
            }

            if record.status == .failed, record.isRetryable {
                HStack {
                    Text(record.failure?.message ?? "后台处理失败")
                        .font(.caption)
                        .foregroundStyle(.red)
                    Spacer()
                    Button("重试加工") {
                        Task { await model.retry(recordId: record.id) }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                }
            }
        }
        .padding(12)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(Color(nsColor: .controlBackgroundColor))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(Color.primary.opacity(0.06), lineWidth: 1)
        )
        .contextMenu {
            Button("查看详情") { env.openRecord(id: record.id) }
            Button("就这条记录提问") { env.askAboutRecord(id: record.id) }
            Divider()
            Button("删除", role: .destructive) {
                Task { await model.deleteRecord(id: record.id) }
            }
        }
    }

    private func pasteFromClipboard(model: MacCaptureModel) {
        switch MacAttachmentHelper.readPasteboard(timeZone: env.session.timeZone) {
        case .attachments(let items):
            model.addAttachments(items)
        case .text(let text):
            if model.draftText.isEmpty {
                model.draftText = text
            } else {
                model.draftText += "\n" + text
            }
        case .empty:
            break
        }
    }

    private func handleDroppedProviders(_ providers: [NSItemProvider], model: MacCaptureModel) -> Bool {
        var matched = false
        for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
            matched = true
            provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                let url: URL?
                if let data = item as? Data {
                    url = URL(dataRepresentation: data, relativeTo: nil)
                } else if let direct = item as? URL {
                    url = direct
                } else {
                    url = nil
                }
                guard let url else { return }
                Task { @MainActor in
                    let staged = MacAttachmentHelper.stage(urls: [url])
                    model.addAttachments(staged.attachments, notices: staged.notices)
                }
            }
        }
        return matched
    }
}
