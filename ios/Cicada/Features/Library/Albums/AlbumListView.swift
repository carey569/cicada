import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Observation
import SwiftUI

/// 相册列表的状态（和网页版 `AlbumListPage` 一致）：分页加载，「现在整理」，整理中定时刷新。
@MainActor
@Observable
final class AlbumListModel: LibraryEventObserver {
    /// 分页加载的相册。
    let pager = LibraryPager<AlbumPage>()
    /// 正在发「现在整理」的请求。
    private(set) var isStartingOrganize = false
    /// 底部短提示。
    var toast: String?
    /// 出错的提示框。
    var errorMessage: String?

    @ObservationIgnored private let albums: any AlbumsGateway

    init(albums: any AlbumsGateway) {
        self.albums = albums
        pager.setFetch { [weak self] page in
            guard let self else { throw CancellationError() }
            return try await self.albums.albums(page: page)
        }
        LibraryEvents.shared.observe(self)
    }

    /// 整理任务在排队或执行（页面可见时每 4 秒刷新）。
    var isOrganizing: Bool {
        isStartingOrganize || (pager.firstPage?.isOrganizing ?? false)
    }

    /// 现在整理。
    func organize() {
        guard !isOrganizing else { return }
        isStartingOrganize = true
        Task {
            defer { isStartingOrganize = false }
            do {
                let queued = try await albums.organize()
                toast = queued ? "开始整理，整理好的相册会出现在这里" : "已经在整理了，请稍候"
                await pager.reload()
            } catch {
                guard ErrorMessages.shouldPresent(error) else { return }
                errorMessage = ErrorMessages.message(for: error)
            }
        }
    }

    func handle(_ event: LibraryEvent) {
        switch event {
        case .recordUpdated:
            return
        case .recordDeleted, .albumsChanged:
            // 封面、张数、标题可能变了；回到列表时刷新（``LibraryPager/appeared()``）。
            return
        case .albumRemoved(let id, let message):
            pager.remove(id: id)
            toast = message
        }
    }
}

/// 相册列表：两列卡片（封面、标题、日期跨度、张数）；「现在整理」。
struct AlbumListView: View {
    @State private var model = AlbumListModel(albums: AppEnvironment.albums)
    @Environment(\.scenePhase) private var scenePhase

    /// 整理中多久刷新一次。
    private static let pollInterval: Duration = .seconds(4)

    var body: some View {
        content
            .navigationTitle("相册")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(model.isOrganizing ? "整理中…" : "现在整理") { model.organize() }
                        .disabled(model.isOrganizing)
                }
            }
            .task { await model.pager.appeared() }
            .task(id: isPolling) {
                guard isPolling else { return }
                while !Task.isCancelled {
                    do {
                        try await Task.sleep(for: Self.pollInterval)
                    } catch {
                        return
                    }
                    await model.pager.refresh()
                }
            }
            .errorAlert($model.errorMessage)
            .errorAlert(Binding(get: { model.pager.errorMessage }, set: { model.pager.errorMessage = $0 }))
            .libraryToast($model.toast)
    }

    private var isPolling: Bool {
        (model.pager.firstPage?.isOrganizing ?? false) && scenePhase == .active
    }

    @ViewBuilder
    private var content: some View {
        switch model.pager.phase {
        case .idle, .loading:
            ProgressView()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let message):
            ContentUnavailableView {
                Label("加载失败", systemImage: "exclamationmark.triangle")
            } description: {
                Text(message)
            } actions: {
                Button("重试") { model.pager.retry() }
            }
        case .loaded:
            grid
        }
    }

    private var grid: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if model.isOrganizing, !model.pager.list.items.isEmpty {
                    Label("正在整理照片，新相册会自动出现", systemImage: "sparkles")
                        .font(.subheadline)
                        .foregroundStyle(.tint)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(.tint.opacity(0.12), in: .rect(cornerRadius: 8))
                }
                LazyVGrid(
                    columns: [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)],
                    alignment: .leading,
                    spacing: 16
                ) {
                    ForEach(model.pager.list.items) { album in
                        NavigationLink(value: AlbumRoute(albumId: album.id)) {
                            AlbumCardView(album: album)
                        }
                        .buttonStyle(.plain)
                    }
                }
                if model.pager.list.hasMore {
                    LibraryLoadMoreRow(pager: model.pager)
                }
            }
            .padding()
        }
        .refreshable { await model.pager.reload() }
        .overlay {
            if model.pager.list.items.isEmpty {
                ContentUnavailableView(
                    model.isOrganizing ? "正在整理，稍等一会儿…" : "还没有相册",
                    systemImage: "photo.on.rectangle.angled",
                    description: Text(model.isOrganizing ? "" : "照片每天夜里会自动整理，也可以点「现在整理」。")
                )
            }
        }
    }
}

/// 相册卡片：封面（4:3）、标题、日期跨度 · 张数。
struct AlbumCardView: View {
    let album: AlbumSummary
    @Environment(\.timeZone) private var timeZone

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Color.clear
                .aspectRatio(4 / 3, contentMode: .fit)
                .overlay {
                    if let cover = album.coverThumbnailPath {
                        RemoteImage(cover)
                    } else {
                        Rectangle()
                            .fill(.quaternary)
                            .overlay {
                                Image(systemName: "photo")
                                    .foregroundStyle(.secondary)
                            }
                    }
                }
                .clipShape(.rect(cornerRadius: 10))
            Text(album.title)
                .font(.headline)
                .lineLimit(1)
            Text("\(AlbumSpan.text(start: album.startedAt, end: album.endedAt, in: timeZone)) · \(album.photoCount) 张")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
        .contentShape(.rect)
        .accessibilityElement(children: .combine)
    }
}
