import CicadaApplication
import CicadaDomain
import Foundation

// MARK: - 常规 JSON 响应 DTO

/// 新建会话响应（`ConversationOut`）。
struct ConversationOutDTO: Decodable, Sendable {
    let id: String
}

/// 会话列表项（`ConversationItemOut`）。
public struct ConversationItemDTO: Decodable, Sendable {
    public let id: String
    public let title: String?
    public let lastTurnAt: Date?
    public let preview: String?
    public let turnCount: Int

    public func toDomain() -> ConversationSummary {
        ConversationSummary(
            id: id,
            title: title ?? ChatDefaults.untitledTitle,
            lastTurnAt: lastTurnAt,
            preview: preview,
            turnCount: turnCount
        )
    }
}

/// 会话列表分页（`Page[ConversationItemOut]`）。
public struct ConversationPageDTO: Decodable, Sendable {
    public let items: [ConversationItemDTO]
    public let total: Int
    public let page: Int
    public let pageSize: Int

    public func toDomain() -> ConversationPage {
        ConversationPage(
            items: items.map { $0.toDomain() },
            total: total,
            page: page,
            pageSize: pageSize
        )
    }
}

/// 引用（`CitationOut` / SSE `citation`）。
public struct CitationDTO: Decodable, Sendable {
    public let recordId: String
    public let kind: String
    public let title: String
    public let snippet: String
    public let createdAt: Date

    public func toDomain() -> CitationItem {
        CitationItem(
            recordId: recordId,
            kind: RecordKind(rawValue: kind) ?? .text,
            title: title,
            snippet: snippet,
            createdAt: createdAt
        )
    }
}

/// 对话里的提醒（`ReminderRefOut` / SSE `reminder`）。
public struct ChatReminderDTO: Decodable, Sendable {
    public let reminderId: String
    public let title: String
    public let nextFireAt: Date?
    public let rrule: String?

    public func toDomain() -> ChatReminderItem {
        ChatReminderItem(reminderId: reminderId, title: title, nextFireAt: nextFireAt, rrule: rrule)
    }
}

/// 错误信息（`TurnErrorOut`）。
public struct TurnErrorDTO: Decodable, Sendable {
    public let code: String
    public let message: String

    public func toDomain() -> TurnError {
        TurnError(code: code, message: message)
    }
}

/// 个人信息片段（`SensitiveItemOut`）。
public struct SensitiveItemDTO: Decodable, Sendable {
    public let text: String
    public let kind: String

    public func toDomain() -> SensitiveItem {
        SensitiveItem(text: text, kind: kind)
    }
}

/// 待确认工具调用（`ApprovalOut` / SSE `approval`）。
public struct ApprovalDTO: Decodable, Sendable {
    public let callId: String
    public let name: String
    public let question: String
    public let content: String
    public let items: [SensitiveItemDTO]
    public let note: String
    public let timeoutSeconds: Int

    public func toDomain() -> ApprovalPrompt {
        ApprovalPrompt(
            callId: callId,
            name: name,
            question: question,
            content: content,
            items: items.map { $0.toDomain() },
            note: note,
            timeoutSeconds: timeoutSeconds,
            outcome: .pending
        )
    }
}

/// 一轮（`TurnOut`）。
public struct TurnDTO: Decodable, Sendable {
    public let id: String
    public let status: String
    public let userText: String
    public let answer: String
    public let citations: [CitationDTO]
    public let reminders: [ChatReminderDTO]
    public let error: TurnErrorDTO?
    public let startedAt: Date
    public let pendingApprovals: [ApprovalDTO]?

    public func toDomain() -> ChatTurn {
        ChatTurn(
            id: id,
            status: TurnStatus(rawValue: status) ?? .completed,
            userText: userText,
            answer: answer,
            citations: citations.map { $0.toDomain() },
            reminders: reminders.map { $0.toDomain() },
            error: error?.toDomain(),
            startedAt: startedAt,
            pendingApprovals: (pendingApprovals ?? []).map { $0.toDomain() }
        )
    }
}

/// 会话详情（`ConversationDetailOut`）。
public struct ConversationDetailDTO: Decodable, Sendable {
    public let id: String
    public let title: String?
    public let turns: [TurnDTO]
    public let hasMoreTurns: Bool

    public func toDomain() -> ConversationDetail {
        ConversationDetail(
            id: id,
            title: title ?? ChatDefaults.untitledTitle,
            turns: turns.map { $0.toDomain() }.sorted { $0.startedAt < $1.startedAt },
            hasMoreTurns: hasMoreTurns
        )
    }
}

/// 历史轮次分页（`Page[TurnOut]`）。
public struct TurnPageDTO: Decodable, Sendable {
    public let items: [TurnDTO]
    public let total: Int
    public let page: Int
    public let pageSize: Int

    public func toDomain() -> TurnPage {
        TurnPage(
            items: items.map { $0.toDomain() }.sorted { $0.startedAt < $1.startedAt },
            total: total,
            page: page,
            pageSize: pageSize
        )
    }
}

/// 停止生成响应（`CancelTurnOut`）。
struct CancelTurnDTO: Decodable, Sendable {
    let turnId: String
    let status: String
}

/// 回应确认请求体（`ResolveApprovalIn`）。
struct ResolveApprovalBody: Encodable {
    let allow: Bool
}

/// 回应确认响应（`ResolveApprovalOut`）。
struct ResolveApprovalDTO: Decodable, Sendable {
    let callId: String
    let outcome: String
}

/// 发消息请求体（`SendMessageIn`）。
struct SendMessageBody: Encodable {
    let text: String
}

// MARK: - SSE 事件解码

private struct TurnEventDTO: Decodable {
    let conversationId: String
    let turnId: String
}

private struct TextEventDTO: Decodable {
    let delta: String
}

private struct ToolStartEventDTO: Decodable {
    let callId: String
    let name: String
    let label: String
}

private struct ToolEndEventDTO: Decodable {
    let callId: String
    let name: String
    let ok: Bool
}

private struct ApprovalEndEventDTO: Decodable {
    let callId: String
    let outcome: String
}

private struct UsageEventDTO: Decodable {
    let inputTokens: Int
    let cacheHitTokens: Int
    let outputTokens: Int
}

private struct DoneEventDTO: Decodable {
    let messageId: String?
    let usage: UsageEventDTO
}

private struct StreamErrorEventDTO: Decodable {
    let code: String?
    let message: String?
    let requestId: String?
}

/// 把通用 `SSEMessage` 解析成强类型的 `ChatEvent`（和网页版 `parseChatEvent` 一致）。
public enum ChatEventParser {
    /// 解析一条 SSE 消息：
    /// - `error` 事件直接抛出 `APIError`；
    /// - 未知事件名返回 `nil`（向前兼容）；
    /// - JSON 损坏或字段缺失抛出 `STREAM_INTERRUPTED`。
    public static func parse(_ message: SSEMessage) throws -> ChatEvent? {
        let data = Data(message.data.utf8)
        let decoder = APIJSON.makeDecoder()

        if message.event == "error" {
            if let dto = try? decoder.decode(StreamErrorEventDTO.self, from: data) {
                throw APIError(
                    code: dto.code ?? APIErrorCode.internalError,
                    message: dto.message ?? "系统繁忙",
                    httpStatus: 200,
                    requestId: dto.requestId
                )
            }
            throw APIError(code: APIErrorCode.internalError, message: "系统繁忙", httpStatus: 200)
        }

        do {
            switch message.event {
            case "turn":
                let dto = try decoder.decode(TurnEventDTO.self, from: data)
                return .turn(conversationId: dto.conversationId, turnId: dto.turnId)
            case "thinking":
                return .thinking
            case "text":
                let dto = try decoder.decode(TextEventDTO.self, from: data)
                return .text(delta: dto.delta)
            case "tool_start":
                let dto = try decoder.decode(ToolStartEventDTO.self, from: data)
                return .toolStart(callId: dto.callId, name: dto.name, label: dto.label)
            case "tool_end":
                let dto = try decoder.decode(ToolEndEventDTO.self, from: data)
                return .toolEnd(callId: dto.callId, name: dto.name, ok: dto.ok)
            case "approval":
                let dto = try decoder.decode(ApprovalDTO.self, from: data)
                return .approval(dto.toDomain())
            case "approval_end":
                let dto = try decoder.decode(ApprovalEndEventDTO.self, from: data)
                guard let outcome = ApprovalOutcome(rawValue: dto.outcome), outcome != .pending else {
                    throw interrupted()
                }
                return .approvalEnd(callId: dto.callId, outcome: outcome)
            case "citation":
                let dto = try decoder.decode(CitationDTO.self, from: data)
                return .citation(dto.toDomain())
            case "reminder":
                let dto = try decoder.decode(ChatReminderDTO.self, from: data)
                return .reminder(dto.toDomain())
            case "done":
                let dto = try decoder.decode(DoneEventDTO.self, from: data)
                return .done(
                    messageId: dto.messageId,
                    usage: ChatUsage(
                        inputTokens: dto.usage.inputTokens,
                        cacheHitTokens: dto.usage.cacheHitTokens,
                        outputTokens: dto.usage.outputTokens
                    )
                )
            default:
                return nil
            }
        } catch let error as APIError {
            throw error
        } catch {
            throw interrupted()
        }
    }

    private static func interrupted() -> APIError {
        APIError(code: APIErrorCode.streamInterrupted, message: "连接中断", httpStatus: 200)
    }
}
