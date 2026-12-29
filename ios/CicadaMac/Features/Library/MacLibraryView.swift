import AppKit
import CicadaDomain
import SwiftUI

/// 「库」桌面双栏视图：左侧搜索筛选与记录/相册列表，右侧完整详情、编辑、原文件下载与「就这条记录提问」。
struct MacLibraryView: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var model: MacLibraryModel?
    @State private var isEditing = false
    @State private var editTitle = ""
    @State private var editTagsText = ""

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
                let created = MacLibraryModel(env: env)
                model = created
                await created.loadRecords()
                if let pendingId = env.pendingRecordId {
                    env.pendingRecordId = nil
                    await created.selectRecord(id: pendingId)
                } else if let first = created.records.first {
                    await created.selectRecord(id: first.id)
                }
            }
        }
        .onChange(of: env.pendingRecordId) { _, newId in
            guard let newId, let model else { return }
            env.pendingRecordId = nil
            model.mode = .records
            Task { await model.selectRecord(id: newId) }
        }
    }

    @ViewBuilder
    private func content(_ model: MacLibraryModel) -> some View {
        @Bindable var bindable = model
        HSplitView {
            // 左侧列表栏
            VStack(spacing: 0) {
                Picker("", selection: $bindable.mode) {
                    ForEach(MacLibraryModel.Mode.allCases) { item in
                        Text(item.label).tag(item)
                    }
                }
                .pickerStyle(.segmented)
                .padding(.horizontal, 14)
                .padding(.top, 12)
                .padding(.bottom, 10)
                .onChange(of: model.mode) { _, next in
                    Task {
                        if next == .albums {
                            await model.loadAlbums()
                        } else {
                            await model.loadRecords()
                        }
                    }
                }

                if model.mode == .records {
                    recordsListColumn(model)
                } else {
                    albumsListColumn(model)
                }
            }
            .frame(minWidth: 300, idealWidth: 340, maxWidth: 420)

            // 右侧详情栏
            Group {
                if model.mode == .records {
                    recordDetailPane(model)
                } else {
                    albumDetailPane(model)
                }
            }
            .frame(minWidth: 420, maxWidth: .infinity, maxHeight: .infinity)
        }
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                if let status = model.statusMessage {
                    Text(status)
                        .font(.caption)
                        .foregroundStyle(MacTheme.accent)
                }
                Button {
                    Task {
                        if model.mode == .records {
                            await model.loadRecords()
                        } else {
                            await model.loadAlbums()
                        }
                    }
                } label: {
                    Label("刷新", systemImage: "arrow.clockwise")
                }
                .keyboardShortcut("r", modifiers: .command)
            }
        }
    }

    @ViewBuilder
    private func recordsListColumn(_ model: MacLibraryModel) -> some View {
        @Bindable var bindable = model
        VStack(spacing: 8) {
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass")
                    .foregroundStyle(.secondary)
                TextField("搜索记录（混合语义 + 关键词）", text: $bindable.searchText)
                    .textFieldStyle(.plain)
                    .onSubmit {
                        Task { await model.loadRecords() }
                    }
                if !model.searchText.isEmpty {
                    Button {
                        model.searchText = ""
                        Task { await model.loadRecords() }
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .glassEffect(.regular.interactive(), in: .capsule)
            .padding(.horizontal, 14)

            ScrollView(.horizontal, showsIndicators: false) {
                GlassEffectContainer(spacing: 6) {
                    HStack(spacing: 6) {
                        kindChip(nil, title: "全部", model: model)
                        ForEach(RecordKind.allCases, id: \.self) { kind in
                            kindChip(kind, title: kind.label, model: model)
                        }
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 2)
                }
            }

            if model.isSemanticDegraded {
                Text("语义检索暂不可用，当前仅展示关键词匹配")
                    .font(.caption2)
                    .foregroundStyle(.orange)
                    .padding(.horizontal, 14)
            }

            Divider()

            if model.isLoadingRecords && model.records.isEmpty {
                ProgressView()
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if model.records.isEmpty {
                ContentUnavailableView("没有匹配的记录", systemImage: "doc.text.magnifyingglass")
            } else {
                List(
                    selection: Binding(
                        get: { model.selectedRecordId },
                        set: { newId in
                            if let newId {
                                Task { await model.selectRecord(id: newId) }
                            }
                        }
                    )
                ) {
                    ForEach(model.records) { record in
                        libraryRecordRow(record)
                            .tag(record.id)
                    }
                    if model.hasMoreRecords {
                        Button("加载更多（共 \(model.totalRecords) 条）") {
                            Task { await model.loadMoreRecords() }
                        }
                        .frame(maxWidth: .infinity)
                        .buttonStyle(.borderless)
                    }
                }
                .listStyle(.inset)
            }
        }
    }

    private func kindChip(_ kind: RecordKind?, title: String, model: MacLibraryModel) -> some View {
        let active = model.selectedKind == kind
        return Button(title) {
            model.selectedKind = kind
            Task { await model.loadRecords() }
        }
        .buttonStyle(.plain)
        .font(.caption.weight(active ? .semibold : .regular))
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .foregroundStyle(active ? .white : .primary)
        .glassEffect(
            active ? .regular.tint(MacTheme.accent).interactive() : .regular.interactive(),
            in: .capsule
        )
    }

    private func libraryRecordRow(_ record: RecordItem) -> some View {
        let tz = env.session.timeZone
        return HStack(alignment: .top, spacing: 10) {
            if record.kind == .image, let thumb = record.file?.thumbnailPath ?? record.file?.displayPath {
                MacRemoteImage(path: thumb, contentMode: .fill, loader: env.imageLoader)
                    .frame(width: 40, height: 40)
                    .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
            } else {
                MacIconBadge(
                    systemName: MacTheme.symbol(for: record.kind),
                    color: MacTheme.color(for: record.kind),
                    size: 28,
                    cornerRadius: 7
                )
            }

            VStack(alignment: .leading, spacing: 3) {
                Text(record.displayTitle)
                    .font(.subheadline.weight(.medium))
                    .lineLimit(2)
                if let match = record.match {
                    Text(match.snippet)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                } else if let summary = record.summary, !summary.isEmpty {
                    Text(summary)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
                Text("\(record.kind.label) · \(DisplayDate.shortDateTime(record.capturedAt, in: tz))")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            }
        }
        .padding(.vertical, 4)
    }

    @ViewBuilder
    private func recordDetailPane(_ model: MacLibraryModel) -> some View {
        if model.isLoadingDetail && model.selectedDetail == nil {
            ProgressView()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if let detail = model.selectedDetail {
            let record = detail.record
            let tz = env.session.timeZone
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    // 头部操作栏
                    HStack(alignment: .top, spacing: 12) {
                        MacIconBadge(
                            systemName: MacTheme.symbol(for: record.kind),
                            color: MacTheme.color(for: record.kind),
                            size: 38,
                            cornerRadius: 10
                        )
                        VStack(alignment: .leading, spacing: 4) {
                            Text(record.displayTitle)
                                .font(.title2.weight(.semibold))
                                .textSelection(.enabled)
                            Text(
                                "#\(record.id) · \(record.kind.label) · \(DisplayDate.dateTime(record.capturedAt, in: tz))"
                            )
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        }
                        Spacer()
                        HStack(spacing: 8) {
                            Button {
                                env.askAboutRecord(id: record.id)
                            } label: {
                                Label("就此提问", systemImage: "bubble.left.and.text.bubble.right")
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(MacTheme.accent)

                            Button {
                                editTitle = record.title ?? record.displayTitle
                                editTagsText = record.tags.joined(separator: ", ")
                                isEditing = true
                            } label: {
                                Label("编辑", systemImage: "pencil")
                            }
                            .buttonStyle(.bordered)

                            if record.file != nil {
                                Button {
                                    Task { await model.downloadFile(for: record) }
                                } label: {
                                    Label("下载", systemImage: "arrow.down.circle")
                                }
                                .buttonStyle(.bordered)
                            }

                            Button(role: .destructive) {
                                Task { await model.deleteRecord(id: record.id) }
                            } label: {
                                Image(systemName: "trash")
                            }
                            .buttonStyle(.bordered)
                        }
                    }

                    // 标签
                    if !record.tags.isEmpty {
                        HStack(spacing: 6) {
                            ForEach(record.tags, id: \.self) { tag in
                                Text("#\(tag)")
                                    .font(.caption)
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 3)
                                    .background(MacTheme.accent.opacity(0.12), in: Capsule())
                                    .foregroundStyle(MacTheme.accent)
                            }
                        }
                    }

                    // 链接卡片
                    if let urlString = record.sourceURL, let url = URL(string: urlString) {
                        HStack {
                            Image(systemName: "globe")
                                .foregroundStyle(.blue)
                            Link(urlString, destination: url)
                                .lineLimit(1)
                            Spacer()
                        }
                        .padding(10)
                        .background(Color.blue.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
                    }

                    // 图片预览
                    if record.kind == .image, let displayPath = record.file?.displayPath {
                        MacRemoteImage(path: displayPath, contentMode: .fit, loader: env.imageLoader)
                            .frame(maxWidth: 680, maxHeight: 460)
                            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    }

                    // 摘要
                    if let summary = record.summary, !summary.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("摘要")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.secondary)
                            Text(summary)
                                .font(.body)
                                .textSelection(.enabled)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
                    }

                    // 正文 / 语音转写 / 原文
                    let bodyText = detail.content.text.isEmpty ? record.rawText : detail.content.text
                    let usesOCRText =
                        record.kind == .image || detail.extras.pages.contains(where: \.isOCR)
                    if !bodyText.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(record.kind == .audio ? "转写正文" : "内容正文")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.secondary)
                            // 所有记录的正文统一按 Markdown 渲染；记录引用可点击跳转，
                            // OCR 转写的竖线表格在图片/扫描件里按表格展示。
                            MacMarkdownView(
                                markdown: bodyText,
                                knownCitationIds: ChatTextParsing.citationIds(in: bodyText),
                                onTapCitation: { recordId in
                                    env.openRecord(id: recordId)
                                },
                                infersOCRTables: usesOCRText
                            )
                            if detail.content.hasMore {
                                Button {
                                    Task { await model.loadMoreContent() }
                                } label: {
                                    if model.isLoadingMoreContent {
                                        ProgressView().controlSize(.small)
                                    } else {
                                        Text("加载更多正文")
                                    }
                                }
                                .buttonStyle(.bordered)
                            }
                        }
                        .padding(14)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
                    }

                    // 警告提示
                    if !record.warningMessages.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(record.warningMessages, id: \.self) { msg in
                                Label(msg, systemImage: "exclamationmark.triangle")
                                    .font(.caption)
                                    .foregroundStyle(.orange)
                            }
                        }
                    }
                }
                .padding(24)
                .frame(maxWidth: 860, alignment: .leading)
                .frame(maxWidth: .infinity, alignment: .center)
            }
            .sheet(isPresented: $isEditing) {
                VStack(alignment: .leading, spacing: 14) {
                    Text("编辑记录")
                        .font(.headline)
                    TextField("标题", text: $editTitle)
                        .textFieldStyle(.roundedBorder)
                    TextField("标签（用逗号分隔）", text: $editTagsText)
                        .textFieldStyle(.roundedBorder)
                    HStack {
                        Spacer()
                        Button("取消") { isEditing = false }
                        Button("保存") {
                            let tags =
                                editTagsText
                                .split { $0 == "," || $0 == "，" }
                                .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                                .filter { !$0.isEmpty }
                            Task {
                                await model.updateRecord(id: record.id, title: editTitle, tags: tags)
                                isEditing = false
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(MacTheme.accent)
                    }
                }
                .padding(20)
                .frame(width: 420)
            }
        } else {
            ContentUnavailableView("选择一条记录查看详情", systemImage: "doc.text")
        }
    }

    @ViewBuilder
    private func albumsListColumn(_ model: MacLibraryModel) -> some View {
        VStack(spacing: 8) {
            HStack {
                Text("共 \(model.albums.count) 个相册")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
                Button(model.isOrganizingAlbums ? "整理中…" : "整理照片") {
                    Task { await model.organizeAlbums() }
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(model.isOrganizingAlbums)
            }
            .padding(.horizontal, 14)

            Divider()

            if model.isLoadingAlbums && model.albums.isEmpty {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if model.albums.isEmpty {
                ContentUnavailableView("还没有相册", systemImage: "photo.on.rectangle.angled")
            } else {
                List(
                    selection: Binding(
                        get: { model.selectedAlbumId },
                        set: { newId in
                            if let newId {
                                Task { await model.selectAlbum(id: newId) }
                            }
                        }
                    )
                ) {
                    ForEach(model.albums) { album in
                        HStack(spacing: 10) {
                            if let cover = album.coverThumbnailPath {
                                MacRemoteImage(path: cover, contentMode: .fill, loader: env.imageLoader)
                                    .frame(width: 44, height: 44)
                                    .clipShape(RoundedRectangle(cornerRadius: 8))
                            } else {
                                MacIconBadge(systemName: "photo.stack", color: .teal, size: 44)
                            }
                            VStack(alignment: .leading, spacing: 2) {
                                Text(album.title)
                                    .font(.subheadline.weight(.medium))
                                    .lineLimit(1)
                                Text("\(album.photoCount) 张照片")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .padding(.vertical, 3)
                        .tag(album.id)
                    }
                }
                .listStyle(.inset)
            }
        }
    }

    @ViewBuilder
    private func albumDetailPane(_ model: MacLibraryModel) -> some View {
        if let detail = model.selectedAlbumDetail {
            let columns = [GridItem(.adaptive(minimum: 150, maximum: 220), spacing: 12)]
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(detail.title)
                        .font(.title2.weight(.semibold))
                    Text("\(detail.photoCount) 张照片")
                        .font(.caption)
                        .foregroundStyle(.secondary)

                    LazyVGrid(columns: columns, spacing: 12) {
                        ForEach(detail.photos) { photo in
                            Button {
                                env.openRecord(id: photo.recordId)
                            } label: {
                                MacRemoteImage(
                                    path: photo.thumbnailPath,
                                    contentMode: .fill,
                                    loader: env.imageLoader
                                )
                                .frame(height: 150)
                                .frame(maxWidth: .infinity)
                                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                .padding(24)
            }
        } else {
            ContentUnavailableView("选择一个相册浏览照片", systemImage: "photo.on.rectangle")
        }
    }
}
