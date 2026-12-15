import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Observation
import SwiftUI

/// 相册详情的状态和操作（和网页版 `AlbumDetailPage` 一致）：改名、看照片（重复的折叠）、移出照片、解散。
@MainActor
@Observable
final class AlbumDetailModel: LibraryEventObserver {
    /// 加载状态。
    enum Phase: Equatable {
        case loading
        case loaded
        case failed(message: String, isNotFound: Bool)
    }

    let albumId: String

    private(set) var phase: Phase = .loading
    private(set) var album: AlbumDetail?
    /// 展开了重复照片的照片（记录 ID）。
    var expanded: Set<String> = []
    /// 管理模式：可以移出照片、解散相册。
    var isManaging = false
    private(set) var isRenaming = false
    private(set) var removingRecordId: String?
    private(set) var isDissolving = false
    /// 底部短提示。
    var toast: String?
    /// 出错的提示框。
    var errorMessage: String?

    @ObservationIgnored private let albums: any AlbumsGateway
    @ObservationIgnored private var didObserve = false

    init(albumId: String, albums: any AlbumsGateway) {
        self.albumId = albumId
        self.albums = albums
    }

    /// 网格里的格子（重复照片按展开状态折叠）。
    var tiles: [AlbumTile] {
        guard let album else { return [] }
        return AlbumGrid.tiles(for: album.photos, expanded: expanded)
    }

    /// 加载（已经有内容时安静地刷新）。
    func load() async {
        if !didObserve {
            didObserve = true
            LibraryEvents.shared.observe(self)
        }
        do {
            album = try await albums.album(id: albumId)
            phase = .loaded
        } catch {
            guard ErrorMessages.shouldPresent(error) else { return }
            let code = (error as? APIError)?.code
            let isNotFound = code == "ALBUM_NOT_FOUND" || code == APIErrorCode.notFound
            if album == nil || isNotFound {
                album = nil
                phase = .failed(message: ErrorMessages.message(for: error), isNotFound: isNotFound)
            }
        }
    }

    /// 第一次加载失败后重试。
    func retryLoading() {
        phase = .loading
        Task { await load() }
    }

    /// 展开或收起一张照片下面的重复照片。
    func toggle(_ recordId: String) {
        expanded = AlbumGrid.toggling(recordId, in: expanded)
    }

    /// 改名（最多 30 字）。
    func rename(_ draft: String) {
        guard let album,
            let title = TextLimit.titleToSave(draft, current: album.title, limit: TextLimit.albumTitle)
        else { return }
        isRenaming = true
        Task {
            defer { isRenaming = false }
            do {
                self.album = try await albums.rename(albumId: albumId, title: title)
                toast = "已改名，之后自动整理不会再改它"
                LibraryEvents.shared.post(.albumsChanged)
            } catch {
                present(error)
            }
        }
    }

    /// 移出一张照片（连同折叠在它下面的重复照片）。
    ///
    /// - Returns: 相册空了、已经删除时为 true（页面要返回）。
    func remove(_ recordId: String) async -> Bool {
        guard removingRecordId == nil else { return false }
        removingRecordId = recordId
        defer { removingRecordId = nil }
        do {
            let result = try await albums.removePhoto(albumId: albumId, recordId: recordId)
            if result.isAlbumDeleted {
                LibraryEvents.shared.post(.albumRemoved(id: albumId, message: result.message))
                return true
            }
            toast = result.message
            LibraryEvents.shared.post(.albumsChanged)
            await load()
        } catch {
            present(error)
        }
        return false
    }

    /// 解散相册（照片还在库里）。
    ///
    /// - Returns: 成功时为 true（页面要返回）。
    func dissolve() async -> Bool {
        guard !isDissolving else { return false }
        isDissolving = true
        defer { isDissolving = false }
        do {
            _ = try await albums.dissolve(albumId: albumId)
            LibraryEvents.shared.post(.albumRemoved(id: albumId, message: "已解散，照片还在库里"))
            return true
        } catch {
            present(error)
            return false
        }
    }

    func handle(_ event: LibraryEvent) {
        switch event {
        case .recordDeleted(let id):
            // 相册里的照片在详情页被删了：重新取（相册可能也没了）。
            guard album?.contains(recordId: id) == true else { return }
            Task { await load() }
        case .recordUpdated, .albumsChanged, .albumRemoved:
            return
        }
    }

    private func present(_ error: any Error) {
        guard ErrorMessages.shouldPresent(error) else { return }
        errorMessage = ErrorMessages.message(for: error)
    }
}

/// 相册详情：标题（可以改）、日期跨度和张数、简介、三列缩略图（重复的折叠成「+N」，点开展开）；
/// 「管理」里可以移出照片、解散相册。
struct AlbumDetailView: View {
    @State private var model: AlbumDetailModel
    @State private var editingTitle = false
    @State private var confirmingDissolve = false
    @Environment(\.dismiss) private var dismiss
    @Environment(\.timeZone) private var timeZone

    init(albumId: String) {
        _model = State(initialValue: AlbumDetailModel(albumId: albumId, albums: AppEnvironment.albums))
    }

    var body: some View {
        content
            .navigationTitle("相册")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if model.album != nil {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button(model.isManaging ? "完成" : "管理") {
                            withAnimation { model.isManaging.toggle() }
                        }
                    }
                }
            }
            .confirmationDialog("解散这个相册？", isPresented: $confirmingDissolve, titleVisibility: .visible) {
                Button("解散", role: .destructive) { dissolve() }
            } message: {
                Text("照片还在库里，以后不会再自动归进相册。")
            }
            .sheet(isPresented: $editingTitle) {
                LibraryTextEditSheet(
                    title: "改相册名",
                    prompt: "相册名",
                    initialText: model.album?.title ?? "",
                    limit: TextLimit.albumTitle,
                    footer: "改名后，自动整理不会再改它。",
                    onSave: { model.rename($0) }
                )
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
                Label(isNotFound ? "相册不存在或已解散" : "加载失败", systemImage: "photo.on.rectangle.angled")
            } description: {
                Text(isNotFound ? "" : message)
            } actions: {
                if isNotFound {
                    Button("返回") { dismiss() }
                } else {
                    Button("重试") { model.retryLoading() }
                }
            }
        case .loaded:
            if let album = model.album {
                detail(album)
            }
        }
    }

    private func detail(_ album: AlbumDetail) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .firstTextBaseline) {
                    Text(album.title)
                        .font(.title2.bold())
                    Spacer(minLength: 8)
                    Button("编辑") { editingTitle = true }
                        .disabled(model.isRenaming)
                        .accessibilityLabel("改相册名")
                }
                Text(
                    "\(AlbumSpan.text(start: album.startedAt, end: album.endedAt, in: timeZone)) · \(album.photoCount) 张"
                )
                .font(.subheadline)
                .foregroundStyle(.secondary)
                if !album.summary.isEmpty {
                    Text(album.summary)
                }
                if model.isManaging {
                    Text("点照片右上角的 × 移出相册；移出的照片还在库里，以后不会再自动归进相册。")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                LazyVGrid(
                    columns: Array(repeating: GridItem(.flexible(), spacing: 3), count: AlbumGrid.columns),
                    spacing: 3
                ) {
                    ForEach(model.tiles) { tile in
                        tileView(tile)
                    }
                }
                if model.isManaging {
                    Button(role: .destructive) {
                        confirmingDissolve = true
                    } label: {
                        HStack {
                            Spacer()
                            if model.isDissolving {
                                ProgressView()
                            } else {
                                Text("解散相册")
                            }
                            Spacer()
                        }
                    }
                    .buttonStyle(.bordered)
                    .disabled(model.isDissolving)
                    .padding(.top, 12)
                }
            }
            .padding()
        }
        .refreshable { await model.load() }
    }

    private func tileView(_ tile: AlbumTile) -> some View {
        ZStack {
            NavigationLink(value: RecordRoute(recordId: tile.recordId)) {
                Color.clear
                    .aspectRatio(1, contentMode: .fit)
                    .overlay { RemoteImage(tile.thumbnailPath) }
                    .clipShape(.rect(cornerRadius: 4))
                    .opacity(tile.isDuplicate ? 0.8 : 1)
                    .overlay {
                        if tile.isDuplicate {
                            RoundedRectangle(cornerRadius: 4)
                                .strokeBorder(.secondary, style: StrokeStyle(lineWidth: 2, dash: [5, 3]))
                        }
                    }
                    .contentShape(.rect)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(tile.label)
        }
        .overlay(alignment: .bottomTrailing) {
            if case .photo(let count, let isExpanded) = tile.role, count > 0 {
                Button {
                    withAnimation { model.toggle(tile.recordId) }
                } label: {
                    Text(isExpanded ? "收起" : "+\(count)")
                        .font(.caption.bold())
                        .foregroundStyle(.white)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(.black.opacity(0.55), in: .capsule)
                }
                .buttonStyle(.plain)
                .padding(4)
                .accessibilityLabel("\(isExpanded ? "收起" : "展开") \(count) 张相似照片")
            }
        }
        .overlay(alignment: .topTrailing) {
            if model.isManaging, !tile.isDuplicate {
                Button {
                    remove(tile)
                } label: {
                    ZStack {
                        Circle().fill(.black.opacity(0.55))
                        if model.removingRecordId == tile.recordId {
                            ProgressView().tint(.white)
                        } else {
                            Image(systemName: "xmark")
                                .font(.caption.bold())
                                .foregroundStyle(.white)
                        }
                    }
                    .frame(width: 28, height: 28)
                    .padding(4)
                    .contentShape(.rect)
                }
                .buttonStyle(.plain)
                .disabled(model.removingRecordId != nil)
                .accessibilityLabel("把「\(tile.label)」移出相册")
            }
        }
    }

    private func remove(_ tile: AlbumTile) {
        Task {
            if await model.remove(tile.recordId) {
                dismiss()
            }
        }
    }

    private func dissolve() {
        Task {
            if await model.dissolve() {
                dismiss()
            }
        }
    }
}
