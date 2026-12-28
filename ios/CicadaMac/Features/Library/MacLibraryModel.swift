import AppKit
import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 「库」桌面端状态：记录列表/混合搜索、记录详情/编辑/下载、相册列表与详情。
@MainActor
@Observable
final class MacLibraryModel {
    enum Mode: String, CaseIterable, Identifiable {
        case records
        case albums

        var id: String { rawValue }
        var label: String {
            switch self {
            case .records: "全部记录"
            case .albums: "相册"
            }
        }
    }

    var mode: Mode = .records
    var searchText: String = ""
    var selectedKind: RecordKind?

    private(set) var records: [RecordItem] = []
    private(set) var totalRecords = 0
    private(set) var hasMoreRecords = false
    private(set) var isSemanticDegraded = false
    private(set) var isLoadingRecords = false

    var selectedRecordId: String?
    private(set) var selectedDetail: RecordDetail?
    private(set) var isLoadingDetail = false
    private(set) var isLoadingMoreContent = false

    private(set) var albums: [AlbumSummary] = []
    private(set) var isOrganizingAlbums = false
    private(set) var isLoadingAlbums = false
    var selectedAlbumId: String?
    private(set) var selectedAlbumDetail: AlbumDetail?

    private(set) var errorMessage: String?
    private(set) var statusMessage: String?

    @ObservationIgnored private var currentPage = 1
    @ObservationIgnored private let env: MacAppEnvironment

    init(env: MacAppEnvironment) {
        self.env = env
    }

    func loadRecords() async {
        guard env.session.isSignedIn else { return }
        isLoadingRecords = true
        errorMessage = nil
        defer { isLoadingRecords = false }
        do {
            let query = RecordQuery(
                text: searchText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : searchText,
                kinds: selectedKind.map { [$0] } ?? [],
                page: 1,
                pageSize: 30
            )
            let page = try await env.records.records(query)
            records = page.items
            totalRecords = page.total
            currentPage = 1
            hasMoreRecords = page.hasMore
            isSemanticDegraded = page.isSemanticSearchDegraded
            if let currentId = selectedRecordId, !records.contains(where: { $0.id == currentId }), selectedDetail == nil
            {
                selectedRecordId = records.first?.id
            }
        } catch is CancellationError {
            return
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func loadMoreRecords() async {
        guard hasMoreRecords, !isLoadingRecords else { return }
        do {
            let nextPage = currentPage + 1
            let query = RecordQuery(
                text: searchText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : searchText,
                kinds: selectedKind.map { [$0] } ?? [],
                page: nextPage,
                pageSize: 30
            )
            let page = try await env.records.records(query)
            let seen = Set(records.map(\.id))
            records.append(contentsOf: page.items.filter { !seen.contains($0.id) })
            currentPage = nextPage
            hasMoreRecords = page.hasMore
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func selectRecord(id: String) async {
        selectedRecordId = id
        isLoadingDetail = true
        errorMessage = nil
        defer { isLoadingDetail = false }
        do {
            selectedDetail = try await env.records.record(id: id)
        } catch is CancellationError {
            return
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func loadMoreContent() async {
        guard let detail = selectedDetail, let nextOffset = detail.content.nextOffset, !isLoadingMoreContent else {
            return
        }
        isLoadingMoreContent = true
        defer { isLoadingMoreContent = false }
        do {
            let next = try await env.records.record(id: detail.id, contentOffset: nextOffset)
            selectedDetail = detail.appendingContent(next.content)
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func updateRecord(id: String, title: String, tags: [String]) async {
        do {
            let updated = try await env.records.update(recordId: id, title: title, tags: tags)
            if let idx = records.firstIndex(where: { $0.id == id }) {
                records[idx] = updated
            }
            if let detail = selectedDetail, detail.id == id {
                selectedDetail = RecordDetail(record: updated, content: detail.content, extras: detail.extras)
            }
            showStatus("已保存修改")
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func deleteRecord(id: String) async {
        do {
            _ = try await env.records.delete(recordId: id)
            records.removeAll { $0.id == id }
            if selectedRecordId == id {
                selectedRecordId = records.first?.id
                selectedDetail = nil
                if let nextId = selectedRecordId {
                    await selectRecord(id: nextId)
                }
            }
            env.captureRefreshTick += 1
            showStatus("已删除记录")
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func downloadFile(for record: RecordItem) async {
        guard let file = record.file else { return }
        do {
            let request = APIRequest(method: .get, path: file.downloadPath, timeout: 120, headers: ["Accept": "*/*"])
            let (data, _) = try await env.apiClient.data(for: request)
            let panel = NSSavePanel()
            panel.nameFieldStringValue = file.displayName
            if panel.runModal() == .OK, let dest = panel.url {
                try data.write(to: dest, options: .atomic)
                showStatus("已保存到 \(dest.lastPathComponent)")
            }
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    // MARK: - 相册

    func loadAlbums() async {
        guard env.session.isSignedIn else { return }
        isLoadingAlbums = true
        defer { isLoadingAlbums = false }
        do {
            let page = try await env.albums.albums(page: 1, pageSize: 50)
            albums = page.items
            isOrganizingAlbums = page.isOrganizing
            if selectedAlbumId == nil, let first = albums.first {
                await selectAlbum(id: first.id)
            }
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func selectAlbum(id: String) async {
        selectedAlbumId = id
        do {
            selectedAlbumDetail = try await env.albums.album(id: id)
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func organizeAlbums() async {
        do {
            let started = try await env.albums.organize()
            isOrganizingAlbums = true
            showStatus(started ? "已开始后台整理相册" : "相册整理任务正在进行中")
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    private func showStatus(_ text: String) {
        statusMessage = text
        Task {
            try? await Task.sleep(for: .seconds(2.5))
            if statusMessage == text { statusMessage = nil }
        }
    }
}
