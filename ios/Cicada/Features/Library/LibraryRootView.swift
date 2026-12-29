import CicadaDomain
import SwiftUI

/// 「库」的根视图：全部记录，可以搜索（关键词 + 语义）、按类型、标签、时间筛选；入口「相册」。
struct LibraryRootView: View {
    var body: some View {
        NavigationStack {
            LibraryListScreen(model: LibraryFeature.shared.list)
                .navigationDestination(for: RecordRoute.self) { RecordDetailView(recordId: $0.recordId) }
                .navigationDestination(for: AlbumRoute.self) { AlbumDetailView(albumId: $0.albumId) }
                .navigationDestination(for: AlbumListRoute.self) { _ in AlbumListView() }
        }
    }
}

/// 记录列表页。
struct LibraryListScreen: View {
    @Bindable var model: LibraryListModel
    @Environment(\.scenePhase) private var scenePhase

    /// 停止输入多久后搜索。
    private static let searchDebounce: Duration = .milliseconds(300)
    /// 有记录在识别中时多久刷新一次。
    private static let pollInterval: Duration = .seconds(3)

    var body: some View {
        content
            .drawerEdgeSwipe()
            .navigationTitle("库")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    DrawerMenuButton()
                }
                ToolbarItem(placement: .topBarTrailing) {
                    NavigationLink(value: AlbumListRoute()) {
                        Label("相册", systemImage: "photo.on.rectangle.angled")
                            .labelStyle(.titleAndIcon)
                    }
                }
            }
            .searchable(text: $model.searchText, prompt: "搜索记录")
            .onSubmit(of: .search) { model.commitSearch() }
            .task(id: model.searchText) {
                do {
                    try await Task.sleep(for: Self.searchDebounce)
                } catch {
                    return
                }
                model.commitSearch()
            }
            .safeAreaInset(edge: .top, spacing: 0) {
                LibraryFilterBar(model: model)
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
            .errorAlert(Binding(get: { model.pager.errorMessage }, set: { model.pager.errorMessage = $0 }))
    }

    /// 有记录在识别中，且页面在前台（推到详情、切到别的标签时 `.task` 自动取消）。
    private var isPolling: Bool {
        model.hasProcessing && scenePhase == .active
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
            list
        }
    }

    private var list: some View {
        List {
            if model.isDegraded {
                Label("部分检索暂时不可用，结果可能不完整", systemImage: "exclamationmark.triangle")
                    .font(.footnote)
                    .foregroundStyle(.orange)
                    .listRowBackground(Color.orange.opacity(0.12))
            }
            ForEach(model.items) { item in
                NavigationLink(value: RecordRoute(recordId: item.id)) {
                    LibraryRecordRow(item: item) { model.setTag($0) }
                }
            }
            if model.pager.list.hasMore {
                LibraryLoadMoreRow(pager: model.pager)
            }
        }
        .listStyle(.insetGrouped)
        .listSectionSpacing(.compact)
        .scrollDismissesKeyboard(.immediately)
        .scrollEdgeEffectStyle(.soft, for: [.top, .bottom])
        .refreshable { await model.pager.reload() }
        .overlay {
            if model.items.isEmpty {
                ContentUnavailableView(model.emptyMessage, systemImage: "tray")
            }
        }
    }
}

/// 列表底部：滚到这里自动加载下一页；失败时显示「重试」。
struct LibraryLoadMoreRow<Page: LibraryPageContent>: View {
    let pager: LibraryPager<Page>

    var body: some View {
        HStack {
            Spacer()
            if let error = pager.loadMoreError {
                VStack(spacing: 6) {
                    Text(error)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    Button("重试") {
                        Task { await pager.loadMore(automatically: false) }
                    }
                    .buttonStyle(.borderless)
                }
            } else {
                ProgressView()
                    .task(id: LoadKey(pages: pager.list.loadedPages, busy: pager.isLoadingMore || pager.isRefreshing)) {
                        await pager.loadMore(automatically: true)
                    }
            }
            Spacer()
        }
        .padding(.vertical, 8)
        .listRowSeparator(.hidden)
    }

    /// 页数变了、忙完了都再试一次（还能看到这一行说明还没填满屏幕）。
    private struct LoadKey: Hashable {
        let pages: Int
        let busy: Bool
    }
}
