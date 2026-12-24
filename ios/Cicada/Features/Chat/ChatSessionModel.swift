import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 单个对话页的状态与流式控制（对应网页版 `useChatStream` + `useConversation` + `useEarlierTurns` + `useResolveApproval`）。
@MainActor
@Observable
final class ChatSessionModel {
    enum Phase: Equatable {
        case idle
        case loading
        case loaded
        case failed(message: String, isNotFound: Bool)
    }

    /// 还没拿到 `turnId` 就点「停止」时，最多等这么久再强行断开（和网页版 `STOP_WAIT_MS` 一致）。
    private static let stopWaitSeconds: Double = 5

    /// 当前会话 ID；nil 表示新对话。
    private(set) var conversationId: String?
    /// 会话详情（最近 30 轮）。
    private(set) var detail: ConversationDetail?
    /// 更早的历史轮次（按时间升序，排在 `detail.turns` 前面）。
    private(set) var earlierTurns: [ChatTurn] = []
    /// 是否还有更早的轮次可以加载。
    private(set) var hasMoreEarlier = false
    /// 正在加载更早的轮次。
    private(set) var isLoadingEarlier = false
    /// 本地正在生成（或刚结束、服务端详情还没刷回）的一轮。
    private(set) var pending: PendingTurn?
    /// 加载阶段。
    private(set) var phase: Phase = .idle
    /// 底部输入框文字。
    var inputText = ""
    /// 正在提交「允许 / 不允许」的工具调用 ID。
    private(set) var resolvingApprovals: Set<String> = []
    /// 确认操作失败的局部错误提示（按 callId）。
    private(set) var approvalErrors: [String: String] = [:]
    /// 一般性提示弹窗。
    var errorMessage: String?

    @ObservationIgnored private let gateway: any ChatGateway
    @ObservationIgnored private let onConversationsChanged: @MainActor () -> Void
    @ObservationIgnored private var streamTask: Task<Void, Never>?
    @ObservationIgnored private var stopFallbackTask: Task<Void, Never>?
    @ObservationIgnored private var activeRunId: UUID?
    @ObservationIgnored private var cancelRequested = false
    @ObservationIgnored private var textBuffer = ""
    @ObservationIgnored private var flushTask: Task<Void, Never>?
    @ObservationIgnored private var nextEarlierPage = 2
    @ObservationIgnored private var detailGeneration = 0
    @ObservationIgnored private var isRefreshing = false

    init(gateway: any ChatGateway, onConversationsChanged: @escaping @MainActor () -> Void) {
        self.gateway = gateway
        self.onConversationsChanged = onConversationsChanged
    }

    /// 正在接收流式回答。
    var isStreaming: Bool { pending?.status == .streaming }

    /// 导航栏标题。
    var displayTitle: String { detail?.title ?? ChatDefaults.untitledTitle }

    /// 合并更早轮次、当前详情与本地流式轮次后的展示列表。
    var displayTurns: [DisplayTurn] {
        DisplayTurn.merge(
            serverTurns: earlierTurns + (detail?.turns ?? []),
            pending: pending,
            errorMessages: ErrorMessages.table
        )
    }

    /// 服务端有轮次在后台跑且本地不在接收流：前台每 3 秒刷新一次。
    var needsRunningPoll: Bool {
        !isStreaming && (detail?.hasRunningTurn ?? false)
    }

    // MARK: - 会话切换与加载

    /// 开始一个新对话（断开当前流，让服务端后台自己跑完）。
    func startNewConversation(prefill: String = "") {
        disconnectStream()
        detailGeneration += 1
        conversationId = nil
        detail = nil
        earlierTurns = []
        hasMoreEarlier = false
        isLoadingEarlier = false
        nextEarlierPage = 2
        pending = nil
        phase = .idle
        resolvingApprovals = []
        approvalErrors = [:]
        inputText = prefill
    }

    /// 打开某个历史会话。
    func openConversation(id: String) {
        guard id != conversationId || phase != .loaded else { return }
        disconnectStream()
        detailGeneration += 1
        conversationId = id
        detail = nil
        earlierTurns = []
        hasMoreEarlier = false
        isLoadingEarlier = false
        nextEarlierPage = 2
        pending = nil
        resolvingApprovals = []
        approvalErrors = [:]
        Task { await loadDetail() }
    }

    /// 加载当前会话详情。
    func loadDetail() async {
        guard let id = conversationId else {
            phase = .idle
            return
        }
        let currentGen = detailGeneration
        if detail == nil { phase = .loading }
        do {
            let loaded = try await gateway.conversation(id: id)
            guard currentGen == detailGeneration, conversationId == id else { return }
            detail = loaded
            if earlierTurns.isEmpty {
                hasMoreEarlier = loaded.hasMoreTurns
            }
            phase = .loaded
        } catch {
            guard currentGen == detailGeneration, conversationId == id else { return }
            guard ErrorMessages.shouldPresent(error) else {
                if detail == nil { phase = .idle }
                return
            }
            let code = (error as? APIError)?.code
            let notFound = code == APIErrorCode.conversationNotFound || code == APIErrorCode.notFound
            if detail == nil {
                phase = .failed(message: ErrorMessages.message(for: error), isNotFound: notFound)
            } else {
                errorMessage = ErrorMessages.message(for: error)
            }
        }
    }

    /// 安静刷新会话详情（流结束、运行中轮询、回到前台）。
    func refreshSilently() async {
        guard let id = conversationId, !isRefreshing else { return }
        isRefreshing = true
        defer { isRefreshing = false }
        let currentGen = detailGeneration
        guard let loaded = try? await gateway.conversation(id: id),
            currentGen == detailGeneration, conversationId == id
        else { return }
        detail = loaded
        if earlierTurns.isEmpty {
            hasMoreEarlier = loaded.hasMoreTurns
        }
        phase = .loaded
    }

    /// 加载更早的一页轮次（从第 2 页起）。
    func loadEarlierTurns() {
        guard let id = conversationId, hasMoreEarlier, !isLoadingEarlier else { return }
        isLoadingEarlier = true
        let pageToLoad = nextEarlierPage
        let currentGen = detailGeneration
        Task {
            defer { isLoadingEarlier = false }
            do {
                let page = try await gateway.turns(conversationId: id, page: pageToLoad)
                guard currentGen == detailGeneration, conversationId == id else { return }
                // 更早的页插在已有更早轮次前面，同时按 ID 去重
                let existingIds = Set(earlierTurns.map(\.id) + (detail?.turns.map(\.id) ?? []))
                let fresh = page.items.filter { !existingIds.contains($0.id) }
                earlierTurns = fresh + earlierTurns
                nextEarlierPage = pageToLoad + 1
                hasMoreEarlier = page.hasMore
            } catch {
                guard ErrorMessages.shouldPresent(error) else { return }
                errorMessage = ErrorMessages.message(for: error)
            }
        }
    }

    /// 退出登录时重置。
    func reset() {
        startNewConversation()
        errorMessage = nil
    }

    // MARK: - 发消息与停止

    /// 发送输入框里的文字。
    func sendInput() {
        let trimmed = inputText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !isStreaming else { return }
        inputText = ""
        send(trimmed)
    }

    /// 发送指定文字（输入框发送、失败重试都走这里）。
    func send(_ rawText: String) {
        let userText = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !userText.isEmpty, streamTask == nil else { return }
        guard userText.count <= ChatDefaults.maxMessageChars else {
            errorMessage = "消息不能超过 \(ChatDefaults.maxMessageChars) 个字"
            return
        }

        let runId = UUID()
        activeRunId = runId
        cancelRequested = false
        textBuffer = ""
        flushTask?.cancel()
        flushTask = nil
        stopFallbackTask?.cancel()
        stopFallbackTask = nil

        pending = PendingTurn(localId: "local-\(runId.uuidString)", userText: userText)
        if phase == .idle { phase = .loaded }

        let targetConversationId = conversationId
        let idempotencyKey = UUID().uuidString

        streamTask = Task { [weak self] in
            guard let self else { return }
            var resolvedConversationId = targetConversationId
            defer {
                self.flushTextBuffer()
                self.stopFallbackTask?.cancel()
                self.stopFallbackTask = nil
                if self.activeRunId == runId {
                    self.streamTask = nil
                    self.activeRunId = nil
                }
                if let id = resolvedConversationId, self.conversationId == id {
                    Task { await self.refreshSilently() }
                    self.onConversationsChanged()
                }
            }

            do {
                if resolvedConversationId == nil {
                    let createdId = try await self.gateway.createConversation()
                    guard self.activeRunId == runId else { return }
                    resolvedConversationId = createdId
                    self.conversationId = createdId
                    self.onConversationsChanged()
                }
                guard let activeConversationId = resolvedConversationId else { return }
                try Task.checkCancellation()

                let stream = self.gateway.sendMessage(
                    conversationId: activeConversationId,
                    text: userText,
                    idempotencyKey: idempotencyKey
                )
                for try await event in stream {
                    guard self.activeRunId == runId else { break }
                    if case .text(let delta) = event {
                        self.bufferText(delta, for: runId)
                        continue
                    }
                    self.flushTextBuffer()
                    if case .turn(_, let turnId) = event {
                        self.pending?.apply(event)
                        if self.cancelRequested {
                            self.fireCancelAndDisconnect(conversationId: activeConversationId, turnId: turnId)
                            break
                        }
                        continue
                    }
                    if case .reminder = event {
                        ReminderEvents.shared.post(.changed())
                    }
                    self.pending?.apply(event)
                }
                self.flushTextBuffer()
            } catch is CancellationError {
                self.flushTextBuffer()
                if self.activeRunId == runId {
                    self.pending?.finish(status: .stopped)
                }
            } catch {
                self.flushTextBuffer()
                guard self.activeRunId == runId else { return }
                if let apiError = error as? APIError, apiError.isUnauthorized {
                    self.pending?.finish(status: .stopped)
                    return
                }
                let code = (error as? APIError)?.code ?? APIErrorCode.internalError
                let requestId = (error as? APIError)?.requestId
                self.pending?.fail(
                    error: TurnError(code: code, message: ErrorMessages.message(for: error), requestId: requestId)
                )
            }
        }
    }

    /// 停止生成：通知服务端取消这一轮，保留已收到的文字。
    func stop() {
        guard activeRunId != nil else { return }
        flushTextBuffer()
        pending?.finish(status: .stopped)
        if let cid = conversationId, let tid = pending?.turnId {
            fireCancelAndDisconnect(conversationId: cid, turnId: tid)
        } else {
            cancelRequested = true
            let runId = activeRunId
            stopFallbackTask?.cancel()
            stopFallbackTask = Task { [weak self] in
                try? await Task.sleep(for: .seconds(Self.stopWaitSeconds))
                guard let self, !Task.isCancelled, self.activeRunId == runId else { return }
                self.disconnectStream()
            }
        }
    }

    // MARK: - 工具确认

    /// 回应一条需要用户确认的工具调用（允许 / 不允许）。
    func resolveApproval(turnId: String, callId: String, allow: Bool) {
        guard let cid = conversationId, resolvingApprovals.insert(callId).inserted else { return }
        approvalErrors.removeValue(forKey: callId)
        Task {
            defer { resolvingApprovals.remove(callId) }
            do {
                let outcome = try await gateway.resolveApproval(
                    conversationId: cid,
                    turnId: turnId,
                    callId: callId,
                    allow: allow
                )
                pending?.markApproval(callId: callId, outcome: outcome)
                if !isStreaming {
                    await refreshSilently()
                }
            } catch {
                guard ErrorMessages.shouldPresent(error) else { return }
                approvalErrors[callId] = ErrorMessages.message(for: error)
            }
        }
    }

    // MARK: - 内部

    private func bufferText(_ delta: String, for runId: UUID) {
        textBuffer += delta
        guard flushTask == nil else { return }
        flushTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(30))
            guard let self, !Task.isCancelled, self.activeRunId == runId else { return }
            self.flushTextBuffer()
        }
    }

    private func flushTextBuffer() {
        flushTask?.cancel()
        flushTask = nil
        guard !textBuffer.isEmpty else { return }
        let delta = textBuffer
        textBuffer = ""
        pending?.apply(.text(delta: delta))
    }

    private func fireCancelAndDisconnect(conversationId: String, turnId: String) {
        let gateway = self.gateway
        Task { _ = try? await gateway.cancelTurn(conversationId: conversationId, turnId: turnId) }
        disconnectStream()
    }

    private func disconnectStream() {
        stopFallbackTask?.cancel()
        stopFallbackTask = nil
        flushTask?.cancel()
        flushTask = nil
        textBuffer = ""
        cancelRequested = false
        streamTask?.cancel()
        streamTask = nil
        activeRunId = nil
    }
}
