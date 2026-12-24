import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Observation
import SwiftUI

/// 历史会话列表状态（支持分页加载和下拉刷新）。
@MainActor
@Observable
final class ConversationListModel {
    enum Phase: Equatable {
        case idle
        case loading
        case loaded
        case failed(String)
    }

    private(set) var phase: Phase = .idle
    private(set) var items: [ConversationSummary] = []
    private(set) var hasMore = false
    private(set) var isLoadingMore = false
    var errorMessage: String?

    @ObservationIgnored private let gateway: any ChatGateway
    @ObservationIgnored private var currentPage = 0
    @ObservationIgnored private var generation = 0

    init(gateway: any ChatGateway) {
        self.gateway = gateway
    }

    func loadIfNeeded() async {
        switch phase {
        case .idle, .failed:
            await reload()
        case .loading, .loaded:
            await refreshIfLoaded()
        }
    }

    func reload() async {
        generation += 1
        let current = generation
        if items.isEmpty { phase = .loading }
        do {
            let page = try await gateway.conversations(page: 1)
            guard current == generation else { return }
            items = page.items
            hasMore = page.hasMore
            currentPage = 1
            phase = .loaded
        } catch {
            guard current == generation else { return }
            guard ErrorMessages.shouldPresent(error) else {
                if items.isEmpty { phase = .idle }
                return
            }
            let text = ErrorMessages.message(for: error)
            if items.isEmpty {
                phase = .failed(text)
            } else {
                errorMessage = text
            }
        }
    }

    func refreshIfLoaded() async {
        guard phase == .loaded else { return }
        let current = generation
        guard let page = try? await gateway.conversations(page: 1), current == generation else { return }
        items = page.items
        hasMore = page.hasMore
        currentPage = 1
    }

    func loadMore() {
        guard phase == .loaded, hasMore, !isLoadingMore else { return }
        isLoadingMore = true
        let nextPage = currentPage + 1
        let current = generation
        Task {
            defer { isLoadingMore = false }
            do {
                let page = try await gateway.conversations(page: nextPage)
                guard current == generation else { return }
                let existing = Set(items.map(\.id))
                items.append(contentsOf: page.items.filter { !existing.contains($0.id) })
                hasMore = page.hasMore
                currentPage = nextPage
            } catch {
                guard ErrorMessages.shouldPresent(error) else { return }
                errorMessage = ErrorMessages.message(for: error)
            }
        }
    }

    func reset() {
        generation += 1
        phase = .idle
        items = []
        hasMore = false
        isLoadingMore = false
        currentPage = 0
        errorMessage = nil
    }
}

/// 历史对话面板（点左上角列表图标打开）。
struct ConversationListSheet: View {
    let model: ConversationListModel
    let currentId: String?
    let onSelect: (String) -> Void
    let onNewConversation: () -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(\.timeZone) private var timeZone

    var body: some View {
        @Bindable var bindable = model
        NavigationStack {
            content
                .navigationTitle("历史对话")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("关闭") { dismiss() }
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button {
                            dismiss()
                            onNewConversation()
                        } label: {
                            Label("新对话", systemImage: "square.and.pencil")
                        }
                    }
                }
                .task { await model.loadIfNeeded() }
                .errorAlert($bindable.errorMessage)
        }
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
    }

    @ViewBuilder
    private var content: some View {
        switch model.phase {
        case .idle, .loading:
            VStack {
                ThinkingPulseView(label: "正在加载历史对话…")
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let message):
            ContentUnavailableView {
                Label("加载失败", systemImage: "exclamationmark.triangle")
            } description: {
                Text(message)
            } actions: {
                Button("重试") {
                    Task { await model.reload() }
                }
            }
        case .loaded:
            if model.items.isEmpty {
                ContentUnavailableView {
                    Label("还没有历史对话", systemImage: "bubble.left.and.bubble.right")
                } description: {
                    Text("发一条消息就会自动保存对话记录。")
                }
            } else {
                List {
                    ForEach(model.items) { item in
                        Button {
                            dismiss()
                            onSelect(item.id)
                        } label: {
                            row(item)
                        }
                        .tint(.primary)
                        .listRowBackground(
                            item.id == currentId ? ChatTheme.brandAccent.opacity(0.08) : nil
                        )
                        .onAppear {
                            if item.id == model.items.last?.id {
                                model.loadMore()
                            }
                        }
                    }
                    if model.isLoadingMore {
                        HStack {
                            Spacer()
                            ProgressView()
                            Spacer()
                        }
                        .listRowSeparator(.hidden)
                    }
                }
                .listStyle(.insetGrouped)
                .refreshable { await model.reload() }
            }
        }
    }

    private func row(_ item: ConversationSummary) -> some View {
        let isCurrent = item.id == currentId
        return HStack(alignment: .top, spacing: 10) {
            VStack(alignment: .leading, spacing: 5) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(item.title)
                        .font(.body.weight(isCurrent ? .semibold : .medium))
                        .foregroundStyle(isCurrent ? ChatTheme.brandAccent : .primary)
                        .lineLimit(1)
                    Spacer(minLength: 6)
                    if let lastTurnAt = item.lastTurnAt {
                        Text(DisplayDate.shortDateTime(lastTurnAt, in: timeZone))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                if let preview = item.preview, !preview.isEmpty {
                    Text(preview)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                }
                if item.turnCount > 0 {
                    Text("\(item.turnCount) 轮对话")
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                }
            }
            if isCurrent {
                Image(systemName: "checkmark.circle.fill")
                    .font(.subheadline)
                    .foregroundStyle(ChatTheme.brandAccent)
                    .padding(.top, 2)
            }
        }
        .padding(.vertical, 3)
    }
}
