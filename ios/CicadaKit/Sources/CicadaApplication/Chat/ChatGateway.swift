import CicadaDomain
import Foundation

/// 问答对话接口（`/api/v1/conversations`）。
public protocol ChatGateway: Sendable {
    /// 新建会话（`POST /api/v1/conversations`），返回新会话 ID。
    func createConversation() async throws -> String

    /// 会话列表（`GET /api/v1/conversations`），按最后一轮时间倒序。
    func conversations(page: Int, pageSize: Int) async throws -> ConversationPage

    /// 会话详情（`GET /api/v1/conversations/{id}`），含最近 30 轮。
    func conversation(id: String) async throws -> ConversationDetail

    /// 更早的历史轮次（`GET /api/v1/conversations/{id}/turns`），第 1 页最新，页内从旧到新。
    func turns(conversationId: String, page: Int, pageSize: Int) async throws -> TurnPage

    /// 发一条消息并读取 SSE 事件流（`POST /api/v1/conversations/{id}/messages`）。
    ///
    /// - Note: 服务端的 `error` 事件以 `APIError` 抛出；流结束前没收到 `done` 抛出 `STREAM_INTERRUPTED`；
    ///   任务被取消时抛出 `CancellationError`。
    func sendMessage(
        conversationId: String,
        text: String,
        idempotencyKey: String
    ) -> AsyncThrowingStream<ChatEvent, any Error>

    /// 停止正在生成的一轮（`POST /api/v1/conversations/{id}/turns/{turnId}/cancel`）。
    func cancelTurn(conversationId: String, turnId: String) async throws -> TurnStatus

    /// 回应一条需要用户确认的工具调用（`POST /api/v1/conversations/{id}/turns/{turnId}/approvals/{callId}`）。
    func resolveApproval(
        conversationId: String,
        turnId: String,
        callId: String,
        allow: Bool
    ) async throws -> ApprovalOutcome
}

extension ChatGateway {
    /// 用默认分页大小取会话列表。
    public func conversations(page: Int) async throws -> ConversationPage {
        try await conversations(page: page, pageSize: ChatDefaults.conversationPageSize)
    }

    /// 用默认分页大小取更早的轮次。
    public func turns(conversationId: String, page: Int) async throws -> TurnPage {
        try await turns(conversationId: conversationId, page: page, pageSize: ChatDefaults.turnPageSize)
    }
}
