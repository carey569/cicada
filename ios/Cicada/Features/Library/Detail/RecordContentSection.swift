import CicadaAdapters
import CicadaDomain
import QuickLook
import SwiftUI

/// 详情页的「原文」：按类型显示（和网页版 `RecordContentView` 一致），下面是正文（转写、识别出的文字、网页正文）。
///
/// | 类型 | 显示 |
/// |---|---|
/// | 文字 | 正文 |
/// | 语音 | 播放条（先下载），下面是转写 |
/// | 图片 | 预览图，点开全屏缩放；全屏里「下载原图」后分享 |
/// | 链接 | 网站名和地址，点开在 App 内的 Safari 视图里打开 |
/// | 文件 | 名字和大小，下载后 QuickLook 预览或分享 |
struct RecordContentSection: View {
    let detail: RecordDetail
    let model: RecordDetailModel

    @State private var showingImage = false
    @State private var webPage: LibraryWebPage?
    @State private var previewURL: URL?
    @State private var sharedFile: LibrarySharedFile?
    @State private var downloadingAction: FileAction?
    @State private var errorMessage: String?

    private enum FileAction {
        case preview
        case share
    }

    private var record: RecordItem { detail.record }

    var body: some View {
        kindSpecific
        if record.kind != .text, !record.note.isEmpty {
            Text("附言：\(record.note)")
                .font(.subheadline)
                .textSelection(.enabled)
        }
        textBlock
    }

    // MARK: - 按类型

    @ViewBuilder
    private var kindSpecific: some View {
        switch record.kind {
        case .text:
            EmptyView()
        case .audio:
            if let file = record.file {
                LibraryAudioPlayerView(recordId: record.id, file: file, knownDuration: detail.extras.audio?.duration)
            }
        case .image:
            if let file = record.file {
                imagePreview(file)
            }
        case .link:
            linkRow
        case .file:
            if let file = record.file {
                fileRow(file)
            }
        case .insight:
            EmptyView()
        }
    }

    private func imagePreview(_ file: RecordFile) -> some View {
        Button {
            showingImage = true
        } label: {
            RemoteImage(file.displayPath, contentMode: .fit, maxPixelSize: 1600)
                .frame(maxWidth: .infinity, minHeight: 120, maxHeight: 320)
                .clipShape(.rect(cornerRadius: 8))
        }
        .buttonStyle(.plain)
        .accessibilityLabel("查看大图")
        .fullScreenCover(isPresented: $showingImage) {
            LibraryImageViewer(recordId: record.id, file: file, title: record.displayTitle)
        }
    }

    @ViewBuilder
    private var linkRow: some View {
        let web = detail.extras.web
        let address = record.sourceURL ?? web?.finalURL
        if let address {
            Button {
                if let page = LibraryWebPage(address) {
                    webPage = page
                } else {
                    errorMessage = "这个地址打不开"
                }
            } label: {
                HStack(spacing: 12) {
                    Image(systemName: "safari")
                        .font(.title2)
                        .foregroundStyle(.tint)
                    VStack(alignment: .leading, spacing: 2) {
                        if let siteName = web?.siteName, !siteName.isEmpty {
                            Text(siteName)
                                .font(.headline)
                                .foregroundStyle(.primary)
                        }
                        if let title = web?.title, !title.isEmpty, title != web?.siteName {
                            Text(title)
                                .font(.subheadline)
                                .foregroundStyle(.primary)
                                .lineLimit(2)
                        }
                        Text(address)
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                            .lineLimit(2)
                            .truncationMode(.middle)
                    }
                }
            }
            .buttonStyle(.borderless)
            .accessibilityHint("在 App 里打开网页")
            .fullScreenCover(item: $webPage) { page in
                LibrarySafariView(url: page.url) { webPage = nil }
                    .ignoresSafeArea()
            }
            .errorAlert($errorMessage)
        }
    }

    private func fileRow(_ file: RecordFile) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                Image(systemName: "doc")
                    .font(.title2)
                    .foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text(file.displayName)
                        .font(.headline)
                        .lineLimit(2)
                    Text(LibraryFormat.byteSize(file.byteCount))
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }
            HStack(spacing: 12) {
                fileButton("预览", systemImage: "eye", action: .preview, file: file)
                fileButton("分享", systemImage: "square.and.arrow.up", action: .share, file: file)
            }
        }
        .padding(.vertical, 4)
        .quickLookPreview($previewURL)
        .sheet(item: $sharedFile) { shared in
            LibraryShareSheet(items: [shared.url])
                .presentationDetents([.medium, .large])
        }
        .errorAlert($errorMessage)
    }

    private func fileButton(_ title: String, systemImage: String, action: FileAction, file: RecordFile) -> some View {
        Button {
            open(file, for: action)
        } label: {
            HStack(spacing: 6) {
                if downloadingAction == action {
                    ProgressView()
                } else {
                    Image(systemName: systemImage)
                }
                Text(title)
            }
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(.bordered)
        .disabled(downloadingAction != nil)
    }

    private func open(_ file: RecordFile, for action: FileAction) {
        downloadingAction = action
        Task {
            defer { downloadingAction = nil }
            do {
                let url = try await LibraryFileStore.shared.localFile(recordId: record.id, file: file)
                switch action {
                case .preview: previewURL = url
                case .share: sharedFile = LibrarySharedFile(url: url)
                }
            } catch {
                if ErrorMessages.shouldPresent(error) {
                    errorMessage = ErrorMessages.message(for: error)
                }
            }
        }
    }

    // MARK: - 正文

    @ViewBuilder
    private var textBlock: some View {
        let text = model.text
        if !text.isEmpty {
            let isLong = RecordTextCollapse.isLong(text)
            let isCollapsed = isLong && !model.isTextExpanded
            Text(isCollapsed ? RecordTextCollapse.preview(text) : text)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            if isLong {
                Button(model.isTextExpanded ? "收起" : "展开全部") {
                    model.isTextExpanded.toggle()
                }
                .buttonStyle(.borderless)
            }
            if model.hasMoreContent, !isCollapsed {
                Button {
                    model.loadMoreContent()
                } label: {
                    HStack {
                        Text(model.isLoadingMoreContent ? "加载中…" : "加载更多正文")
                        if model.isLoadingMoreContent {
                            Spacer()
                            ProgressView()
                        }
                    }
                }
                .buttonStyle(.borderless)
                .disabled(model.isLoadingMoreContent)
            }
        } else if record.kind == .text {
            Text("没有正文")
                .foregroundStyle(.secondary)
        }
    }
}

/// 全屏看图：双指缩放、双击放大；「下载原图」后弹出分享（可以存到相册、存到「文件」）。
struct LibraryImageViewer: View {
    let recordId: String
    let file: RecordFile
    let title: String

    @State private var image: UIImage?
    @State private var failed = false
    @State private var isDownloading = false
    @State private var sharedFile: LibrarySharedFile?
    @State private var errorMessage: String?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ZStack {
                Color.black.ignoresSafeArea()
                if let image {
                    LibraryZoomableImage(image: image)
                        .ignoresSafeArea()
                        .accessibilityLabel(title)
                } else if failed {
                    ContentUnavailableView("图片加载失败", systemImage: "photo")
                        .foregroundStyle(.white)
                } else {
                    ProgressView()
                        .tint(.white)
                }
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbarBackground(.hidden, for: .navigationBar)
            .toolbarColorScheme(.dark, for: .navigationBar)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button {
                        dismiss()
                    } label: {
                        Label("关闭", systemImage: "xmark")
                    }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button {
                        downloadOriginal()
                    } label: {
                        if isDownloading {
                            ProgressView()
                        } else {
                            Label("下载原图", systemImage: "square.and.arrow.down")
                                .labelStyle(.titleAndIcon)
                        }
                    }
                    .disabled(isDownloading)
                }
            }
        }
        .task { await loadImage() }
        .sheet(item: $sharedFile) { shared in
            LibraryShareSheet(items: [shared.url])
                .presentationDetents([.medium, .large])
        }
        .errorAlert($errorMessage)
    }

    private func loadImage() async {
        do {
            image = try await AppEnvironment.shared.images.image(path: file.displayPath, maxPixelSize: 4096)
        } catch is CancellationError {
            return
        } catch {
            failed = true
        }
    }

    private func downloadOriginal() {
        isDownloading = true
        Task {
            defer { isDownloading = false }
            do {
                let url = try await LibraryFileStore.shared.localFile(recordId: recordId, file: file)
                sharedFile = LibrarySharedFile(url: url)
            } catch {
                if ErrorMessages.shouldPresent(error) {
                    errorMessage = ErrorMessages.message(for: error)
                }
            }
        }
    }
}
