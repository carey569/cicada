import Foundation

/// 问答领域的常用文字和限制。
public enum ChatDefaults {
    /// 还没有标题的会话名（和网页版一致）。
    public static let untitledTitle = "新对话"
    /// 单条消息最大字符数（和后端 `MAX_MESSAGE_CHARS` 一致）。
    public static let maxMessageChars = 8000
    /// 会话列表每页条数。
    public static let conversationPageSize = 20
    /// 历史轮次每页条数。
    public static let turnPageSize = 30
    /// 空对话时的示例问题（和网页版一致）。
    public static let suggestedQuestions = [
        "我最近记了哪些想法？",
        "明天早上 8 点提醒我跑步",
        "帮我总结一下这周的记录",
    ]

    /// 记录详情页「就这条记录提问」的预填文字（和网页版 `ask-about-record.ts` 一致）。
    public static func prefillForRecord(id: String) -> String {
        "关于这条记录 [#\(id)]："
    }
}

/// 会话列表里的一项。
public struct ConversationSummary: Sendable, Equatable, Identifiable {
    /// 会话 ID。
    public let id: String
    /// 标题（后端为空时已是「新对话」）。
    public let title: String
    /// 最后一轮的时间。
    public let lastTurnAt: Date?
    /// 最近一次完成回答的开头预览。
    public let preview: String?
    /// 轮数。
    public let turnCount: Int

    /// 创建。
    public init(id: String, title: String, lastTurnAt: Date?, preview: String?, turnCount: Int) {
        self.id = id
        self.title = title
        self.lastTurnAt = lastTurnAt
        self.preview = preview
        self.turnCount = turnCount
    }
}

/// 会话列表的一页。
public struct ConversationPage: Sendable, Equatable {
    /// 这一页的会话。
    public let items: [ConversationSummary]
    /// 总条数。
    public let total: Int
    /// 页码（从 1 开始）。
    public let page: Int
    /// 每页条数。
    public let pageSize: Int

    /// 创建。
    public init(items: [ConversationSummary], total: Int, page: Int, pageSize: Int) {
        self.items = items
        self.total = total
        self.page = page
        self.pageSize = pageSize
    }

    /// 后面还有没有下一页。
    public var hasMore: Bool { page * pageSize < total }
}

/// 回答里引用的一条记录。
public struct CitationItem: Sendable, Equatable, Identifiable {
    /// 记录 ID。
    public let recordId: String
    /// 记录类型。
    public let kind: RecordKind
    /// 标题。
    public let title: String
    /// 命中片段。
    public let snippet: String
    /// 记录时间。
    public let createdAt: Date

    public var id: String { recordId }

    /// 创建。
    public init(recordId: String, kind: RecordKind, title: String, snippet: String, createdAt: Date) {
        self.recordId = recordId
        self.kind = kind
        self.title = title
        self.snippet = snippet
        self.createdAt = createdAt
    }
}

/// 对话里创建或修改的一条提醒。
public struct ChatReminderItem: Sendable, Equatable, Identifiable {
    /// 提醒 ID。
    public let reminderId: String
    /// 标题。
    public let title: String
    /// 下一次提醒时间。
    public let nextFireAt: Date?
    /// 重复规则。
    public let rrule: String?

    public var id: String { reminderId }

    /// 创建。
    public init(reminderId: String, title: String, nextFireAt: Date?, rrule: String?) {
        self.reminderId = reminderId
        self.title = title
        self.nextFireAt = nextFireAt
        self.rrule = rrule
    }
}

/// 本轮正在或已经调用的一个工具。
public struct ToolStatus: Sendable, Equatable, Identifiable {
    /// 工具调用 ID。
    public let callId: String
    /// 工具名（如 `search_records`）。
    public let name: String
    /// 展示给用户看的中文说明（如「正在检索记录…」）。
    public let label: String
    /// `nil` 表示进行中，`true` 成功，`false` 失败。
    public let ok: Bool?

    public var id: String { callId }

    /// 创建。
    public init(callId: String, name: String, label: String, ok: Bool?) {
        self.callId = callId
        self.name = name
        self.label = label
        self.ok = ok
    }
}

/// 服务端一轮的状态。
public enum TurnStatus: String, Sendable, Equatable {
    /// 正在运行。
    case running
    /// 已完成。
    case completed
    /// 失败。
    case failed
    /// 用户停止。
    case cancelled
}

/// 待确认工具调用里检出的一处个人信息。
public struct SensitiveItem: Sendable, Equatable {
    /// 原样出现在 `content` 里的片段。
    public let text: String
    /// 类别，如「手机号」「姓名+病情」。
    public let kind: String

    /// 创建。
    public init(text: String, kind: String) {
        self.text = text
        self.kind = kind
    }
}

/// 一条确认请求的结果。
public enum ApprovalOutcome: String, Sendable, Equatable {
    /// 等待用户确认。
    case pending
    /// 用户允许。
    case allowed
    /// 用户不允许。
    case denied
    /// 超时自动按不允许处理。
    case expired

    /// 结束后的中文说明（和网页版 `ApprovalCard` 一致）。
    public var resultText: String? {
        switch self {
        case .pending: nil
        case .allowed: "已允许，继续搜索"
        case .denied: "没有发送"
        case .expired: "超时没有确认，没有发送"
        }
    }
}

/// 一个需要用户确认的工具调用（例如联网搜索词里含有个人信息）。
public struct ApprovalPrompt: Sendable, Equatable, Identifiable {
    /// 工具调用 ID。
    public let callId: String
    /// 工具名，如 `web_search`。
    public let name: String
    /// 问用户的话。
    public let question: String
    /// 实际要发出去的内容（如完整的搜索词）。
    public let content: String
    /// 检出的个人信息片段。
    public let items: [SensitiveItem]
    /// 补充说明（如隐私检查没有完成）；没有时为空字符串。
    public let note: String
    /// 超时秒数。
    public let timeoutSeconds: Int
    /// 当前结果。
    public let outcome: ApprovalOutcome

    public var id: String { callId }

    /// 超时分钟数（至少 1 分钟，用于界面提示）。
    public var timeoutMinutes: Int {
        max(1, Int((Double(timeoutSeconds) / 60.0).rounded()))
    }

    /// 创建。
    public init(
        callId: String,
        name: String,
        question: String,
        content: String,
        items: [SensitiveItem],
        note: String,
        timeoutSeconds: Int,
        outcome: ApprovalOutcome = .pending
    ) {
        self.callId = callId
        self.name = name
        self.question = question
        self.content = content
        self.items = items
        self.note = note
        self.timeoutSeconds = timeoutSeconds
        self.outcome = outcome
    }

    /// 换一个结果状态。
    public func withOutcome(_ outcome: ApprovalOutcome) -> ApprovalPrompt {
        ApprovalPrompt(
            callId: callId,
            name: name,
            question: question,
            content: content,
            items: items,
            note: note,
            timeoutSeconds: timeoutSeconds,
            outcome: outcome
        )
    }
}

/// 一轮的错误信息。
public struct TurnError: Sendable, Equatable {
    /// 错误码。
    public let code: String
    /// 给用户看的中文说明。
    public let message: String
    /// 请求编号（排查问题用）。
    public let requestId: String?

    /// 创建。
    public init(code: String, message: String, requestId: String? = nil) {
        self.code = code
        self.message = message
        self.requestId = requestId
    }
}

/// 服务端返回的一轮对话。
public struct ChatTurn: Sendable, Equatable, Identifiable {
    /// 轮次 ID。
    public let id: String
    /// 状态。
    public let status: TurnStatus
    /// 用户原话。
    public let userText: String
    /// 助手回答正文（失败时为空）。
    public let answer: String
    /// 引用的记录。
    public let citations: [CitationItem]
    /// 创建或修改的提醒。
    public let reminders: [ChatReminderItem]
    /// 错误信息。
    public let error: TurnError?
    /// 开始时间。
    public let startedAt: Date
    /// 运行中的轮次还在等确认的工具调用。
    public let pendingApprovals: [ApprovalPrompt]

    /// 创建。
    public init(
        id: String,
        status: TurnStatus,
        userText: String,
        answer: String,
        citations: [CitationItem],
        reminders: [ChatReminderItem],
        error: TurnError?,
        startedAt: Date,
        pendingApprovals: [ApprovalPrompt]
    ) {
        self.id = id
        self.status = status
        self.userText = userText
        self.answer = answer
        self.citations = citations
        self.reminders = reminders
        self.error = error
        self.startedAt = startedAt
        self.pendingApprovals = pendingApprovals
    }
}

/// 会话详情（含最近 30 轮，按时间从旧到新）。
public struct ConversationDetail: Sendable, Equatable {
    /// 会话 ID。
    public let id: String
    /// 标题。
    public let title: String
    /// 最近的轮次（从旧到新）。
    public let turns: [ChatTurn]
    /// 还有没有更早的轮次。
    public let hasMoreTurns: Bool

    /// 创建。
    public init(id: String, title: String, turns: [ChatTurn], hasMoreTurns: Bool) {
        self.id = id
        self.title = title
        self.turns = turns
        self.hasMoreTurns = hasMoreTurns
    }

    /// 是否有轮次还在服务端运行。
    public var hasRunningTurn: Bool {
        turns.contains { $0.status == .running }
    }
}

/// 更早轮次的一页。
public struct TurnPage: Sendable, Equatable {
    /// 页内轮次（按时间从旧到新）。
    public let items: [ChatTurn]
    /// 总轮数。
    public let total: Int
    /// 页码（第 1 页是最新的）。
    public let page: Int
    /// 每页轮数。
    public let pageSize: Int

    /// 创建。
    public init(items: [ChatTurn], total: Int, page: Int, pageSize: Int) {
        self.items = items
        self.total = total
        self.page = page
        self.pageSize = pageSize
    }

    /// 还有没有更早的下一页。
    public var hasMore: Bool { page * pageSize < total }
}

/// 本轮 token 用量。
public struct ChatUsage: Sendable, Equatable {
    public let inputTokens: Int
    public let cacheHitTokens: Int
    public let outputTokens: Int

    public init(inputTokens: Int, cacheHitTokens: Int, outputTokens: Int) {
        self.inputTokens = inputTokens
        self.cacheHitTokens = cacheHitTokens
        self.outputTokens = outputTokens
    }
}

/// SSE 对话流事件。
public enum ChatEvent: Sendable, Equatable {
    case turn(conversationId: String, turnId: String)
    case thinking
    case text(delta: String)
    case toolStart(callId: String, name: String, label: String)
    case toolEnd(callId: String, name: String, ok: Bool)
    case approval(ApprovalPrompt)
    case approvalEnd(callId: String, outcome: ApprovalOutcome)
    case citation(CitationItem)
    case reminder(ChatReminderItem)
    case done(messageId: String?, usage: ChatUsage)
}

/// 界面上渲染一轮回答的状态。
public enum AnswerStatus: Sendable, Equatable {
    /// 本地正在接收 SSE 流。
    case streaming
    /// 服务端还在后台跑这一轮（例如断线重进后）。
    case running
    /// 回答完成。
    case done
    /// 用户主动停止。
    case stopped
    /// 回答出错。
    case error
}

/// 本地正在生成（或刚结束、服务端详情还没刷回）的一轮回答。
public struct PendingTurn: Sendable, Equatable {
    public let localId: String
    public let userText: String
    public var turnId: String?
    public var text: String
    public var isThinking: Bool
    public var tools: [ToolStatus]
    public var approvals: [ApprovalPrompt]
    public var citations: [CitationItem]
    public var reminders: [ChatReminderItem]
    public var status: AnswerStatus
    public var error: TurnError?

    public init(localId: String, userText: String) {
        self.localId = localId
        self.userText = userText
        turnId = nil
        text = ""
        isThinking = false
        tools = []
        approvals = []
        citations = []
        reminders = []
        status = .streaming
        error = nil
    }

    /// 应用一条 SSE 事件（结束之后到达的事件一律忽略，但允许记录延迟到达的 `turnId`）。
    public mutating func apply(_ event: ChatEvent) {
        if status != .streaming {
            if case .turn(_, let id) = event { turnId = id }
            return
        }
        switch event {
        case .turn(_, let id):
            turnId = id
        case .thinking:
            isThinking = true
        case .text(let delta):
            text += delta
            isThinking = false
        case .toolStart(let callId, let name, let label):
            tools.append(ToolStatus(callId: callId, name: name, label: label, ok: nil))
        case .toolEnd(let callId, _, let ok):
            tools = tools.map { tool in
                tool.callId == callId
                    ? ToolStatus(callId: tool.callId, name: tool.name, label: tool.label, ok: ok) : tool
            }
        case .approval(let prompt):
            approvals.removeAll { $0.callId == prompt.callId }
            approvals.append(prompt.withOutcome(.pending))
        case .approvalEnd(let callId, let outcome):
            approvals = approvals.map { $0.callId == callId ? $0.withOutcome(outcome) : $0 }
        case .citation(let citation):
            if !citations.contains(where: { $0.recordId == citation.recordId }) {
                citations.append(citation)
            }
        case .reminder(let reminder):
            reminders.removeAll { $0.reminderId == reminder.reminderId }
            reminders.append(reminder)
        case .done:
            isThinking = false
            status = .done
        }
    }

    /// 本地更新一条确认的结果（点击「允许 / 不允许」接口成功后立即反映到卡片上）。
    public mutating func markApproval(callId: String, outcome: ApprovalOutcome) {
        approvals = approvals.map { $0.callId == callId ? $0.withOutcome(outcome) : $0 }
    }

    /// 结束为完成或已停止。
    public mutating func finish(status nextStatus: AnswerStatus) {
        guard status == .streaming else { return }
        isThinking = false
        status = nextStatus
    }

    /// 结束为失败。
    public mutating func fail(error: TurnError) {
        guard status == .streaming else { return }
        isThinking = false
        status = .error
        self.error = error
    }
}

/// 界面渲染用的一轮（统一服务端历史轮次和本地流式轮次）。
public struct DisplayTurn: Sendable, Equatable, Identifiable {
    public let id: String
    public let turnId: String?
    public let userText: String
    public let text: String
    public let status: AnswerStatus
    public let isThinking: Bool
    public let tools: [ToolStatus]
    public let approvals: [ApprovalPrompt]
    public let citations: [CitationItem]
    public let reminders: [ChatReminderItem]
    public let error: TurnError?

    public init(
        id: String,
        turnId: String?,
        userText: String,
        text: String,
        status: AnswerStatus,
        isThinking: Bool,
        tools: [ToolStatus],
        approvals: [ApprovalPrompt],
        citations: [CitationItem],
        reminders: [ChatReminderItem],
        error: TurnError?
    ) {
        self.id = id
        self.turnId = turnId
        self.userText = userText
        self.text = text
        self.status = status
        self.isThinking = isThinking
        self.tools = tools
        self.approvals = approvals
        self.citations = citations
        self.reminders = reminders
        self.error = error
    }

    /// 合并服务端轮次与本地正在生成的一轮（和网页版 `toDisplayTurns` 一致）。
    public static func merge(
        serverTurns: [ChatTurn],
        pending: PendingTurn?,
        errorMessages: [String: String]
    ) -> [DisplayTurn] {
        var seen = Set<String>()
        let unique = serverTurns.filter { seen.insert($0.id).inserted }
        guard let pending else {
            return unique.map { fromServer($0, errorMessages: errorMessages) }
        }
        let match = pending.turnId.flatMap { turnId in unique.first { $0.id == turnId } }
        guard let match else {
            return unique.map { fromServer($0, errorMessages: errorMessages) } + [fromPending(pending)]
        }
        let preferLocal =
            match.status == .running
            || (match.status == .cancelled && match.answer.isEmpty && !pending.text.isEmpty)
        return unique.map { turn in
            if turn.id == match.id, preferLocal {
                return fromPending(pending)
            }
            return fromServer(turn, errorMessages: errorMessages)
        }
    }

    private static func fromServer(_ turn: ChatTurn, errorMessages: [String: String]) -> DisplayTurn {
        let answerStatus: AnswerStatus =
            switch turn.status {
            case .running: .running
            case .completed: .done
            case .failed: .error
            case .cancelled: .stopped
            }
        let mappedError = turn.error.map { err in
            TurnError(code: err.code, message: errorMessages[err.code] ?? err.message, requestId: err.requestId)
        }
        return DisplayTurn(
            id: turn.id,
            turnId: turn.id,
            userText: turn.userText,
            text: turn.answer,
            status: answerStatus,
            isThinking: false,
            tools: [],
            approvals: turn.pendingApprovals,
            citations: turn.citations,
            reminders: turn.reminders,
            error: mappedError
        )
    }

    private static func fromPending(_ pending: PendingTurn) -> DisplayTurn {
        DisplayTurn(
            id: pending.localId,
            turnId: pending.turnId,
            userText: pending.userText,
            text: pending.text,
            status: pending.status,
            isThinking: pending.isThinking,
            tools: pending.tools,
            approvals: pending.approvals,
            citations: pending.citations,
            reminders: pending.reminders,
            error: pending.error
        )
    }
}
