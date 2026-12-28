import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 「问」桌面端状态：会话列表、SSE 流式回答、停止生成、敏感词确认、👍/👎 反馈。
@MainActor
@Observable
final class MacChatModel {
    private(set) var conversations: [ConversationSummary] = []
    private(set) var selectedConversationId: String?
    private(set) var conversationTitle: String = ChatDefaults.untitledTitle
    private(set) var serverTurns: [ChatTurn] = []
    private(set) var pendingTurn: PendingTurn?
    private(set) var isLoadingConversations = false
    private(set) var isLoadingTurns = false
    private(set) var errorMessage: String?
    private(set) var feedbackByTurnId: [String: Int] = [:]

    var inputText: String = ""

    @ObservationIgnored private var streamTask: Task<Void, Never>?
    @ObservationIgnored private let env: MacAppEnvironment

    init(env: MacAppEnvironment) {
        self.env = env
    }

    var displayTurns: [DisplayTurn] {
        DisplayTurn.merge(
            serverTurns: serverTurns,
            pending: pendingTurn,
            errorMessages: ErrorMessages.table
        )
    }

    var isStreaming: Bool {
        pendingTurn?.status == .streaming
    }

    func loadConversations(autoSelectFirst: Bool = true) async {
        guard env.session.isSignedIn else { return }
        isLoadingConversations = true
        defer { isLoadingConversations = false }
        do {
            let page = try await env.chat.conversations(page: 1, pageSize: 40)
            conversations = page.items
            if autoSelectFirst, selectedConversationId == nil, let first = page.items.first {
                await openConversation(id: first.id)
            }
        } catch is CancellationError {
            return
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func startNewConversation() {
        streamTask?.cancel()
        streamTask = nil
        selectedConversationId = nil
        conversationTitle = ChatDefaults.untitledTitle
        serverTurns = []
        pendingTurn = nil
        errorMessage = nil
    }

    func openConversation(id: String) async {
        if selectedConversationId == id, !serverTurns.isEmpty { return }
        streamTask?.cancel()
        streamTask = nil
        selectedConversationId = id
        pendingTurn = nil
        isLoadingTurns = true
        errorMessage = nil
        defer { isLoadingTurns = false }
        do {
            let detail = try await env.chat.conversation(id: id)
            conversationTitle = detail.title
            serverTurns = detail.turns
        } catch is CancellationError {
            return
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func sendCurrentInput() async {
        let trimmed = inputText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !isStreaming else { return }
        inputText = ""
        await send(prompt: trimmed)
    }

    func send(prompt: String) async {
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !isStreaming else { return }
        errorMessage = nil

        let conversationId: String
        if let existing = selectedConversationId {
            conversationId = existing
        } else {
            do {
                let newId = try await env.chat.createConversation()
                selectedConversationId = newId
                conversationId = newId
            } catch {
                errorMessage = MacErrorText.message(for: error)
                return
            }
        }

        let localId = UUID().uuidString
        pendingTurn = PendingTurn(localId: localId, userText: trimmed)
        let idempotencyKey = UUID().uuidString

        streamTask?.cancel()
        streamTask = Task { [weak self] in
            guard let self else { return }
            let stream = self.env.chat.sendMessage(
                conversationId: conversationId,
                text: trimmed,
                idempotencyKey: idempotencyKey
            )
            do {
                for try await event in stream {
                    if Task.isCancelled { break }
                    self.pendingTurn?.apply(event)
                    if case .reminder = event {
                        self.env.remindersRefreshTick += 1
                        Task {
                            await self.env.notifications.sync(askingPermission: false)
                            await self.env.refreshMenuBarReminders()
                        }
                    }
                }
                if self.pendingTurn?.status == .streaming {
                    self.pendingTurn?.finish(status: .done)
                }
            } catch is CancellationError {
                self.pendingTurn?.finish(status: .stopped)
            } catch let apiError as APIError {
                self.pendingTurn?.fail(
                    error: TurnError(
                        code: apiError.code,
                        message: ErrorMessages.message(for: apiError),
                        requestId: apiError.requestId
                    )
                )
            } catch {
                self.pendingTurn?.fail(
                    error: TurnError(code: "UNKNOWN", message: error.localizedDescription)
                )
            }

            if let detail = try? await self.env.chat.conversation(id: conversationId) {
                self.conversationTitle = detail.title
                self.serverTurns = detail.turns
                if self.pendingTurn?.status == .done {
                    self.pendingTurn = nil
                }
            }
            await self.loadConversations(autoSelectFirst: false)
        }
    }

    func stopGenerating() async {
        streamTask?.cancel()
        streamTask = nil
        if let conversationId = selectedConversationId, let turnId = pendingTurn?.turnId {
            _ = try? await env.chat.cancelTurn(conversationId: conversationId, turnId: turnId)
        }
        pendingTurn?.finish(status: .stopped)
    }

    func resolveApproval(turnId: String, callId: String, allow: Bool) async {
        guard let conversationId = selectedConversationId else { return }
        do {
            let outcome = try await env.chat.resolveApproval(
                conversationId: conversationId,
                turnId: turnId,
                callId: callId,
                allow: allow
            )
            pendingTurn?.markApproval(callId: callId, outcome: outcome)
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func submitFeedback(turnId: String, value: Int, comment: String? = nil) async {
        do {
            try await env.evolution.submitFeedback(
                targetType: "turn",
                targetId: turnId,
                value: value,
                comment: comment
            )
            feedbackByTurnId[turnId] = value
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }
}
