import CicadaApplication
import CicadaDomain
import Foundation

/// 用 HTTP + SSE 实现的问答对话接口。
public final class HTTPChatGateway: ChatGateway, Sendable {
    /// SSE 流的单次读取空闲超时（秒）：大于服务端 15 秒心跳间隔，避免思考或等待确认期间误判超时。
    public static let streamIdleTimeout: TimeInterval = 60

    private let client: APIClient
    private let streamSession: URLSession

    /// 创建。
    ///
    /// - Parameters:
    ///   - client: 统一请求客户端。
    ///   - streamSession: 读取 SSE 流用的会话；默认使用更长空闲超时的独立会话（测试时传 `client.session`）。
    public init(client: APIClient, streamSession: URLSession? = nil) {
        self.client = client
        self.streamSession = streamSession ?? APIClient.makeSession(wifiOnly: false, timeout: Self.streamIdleTimeout)
    }

    public func createConversation() async throws -> String {
        let request = try APIRequest.post("/api/v1/conversations", json: [String: String]())
        return try await client.send(request, as: ConversationOutDTO.self).id
    }

    public func conversations(page: Int, pageSize: Int) async throws -> ConversationPage {
        var query = APIQuery()
        query.add("page", page)
        query.add("pageSize", pageSize)
        return try await client.send(.get("/api/v1/conversations", query: query), as: ConversationPageDTO.self)
            .toDomain()
    }

    public func conversation(id: String) async throws -> ConversationDetail {
        try await client.send(.get(Self.path(id)), as: ConversationDetailDTO.self).toDomain()
    }

    public func turns(conversationId: String, page: Int, pageSize: Int) async throws -> TurnPage {
        var query = APIQuery()
        query.add("page", page)
        query.add("pageSize", pageSize)
        return try await client.send(.get("\(Self.path(conversationId))/turns", query: query), as: TurnPageDTO.self)
            .toDomain()
    }

    public func cancelTurn(conversationId: String, turnId: String) async throws -> TurnStatus {
        let path = "\(Self.path(conversationId))/turns/\(APIPath.segment(turnId))/cancel"
        let dto = try await client.send(.post(path), as: CancelTurnDTO.self)
        return TurnStatus(rawValue: dto.status) ?? .cancelled
    }

    public func resolveApproval(
        conversationId: String,
        turnId: String,
        callId: String,
        allow: Bool
    ) async throws -> ApprovalOutcome {
        let path = "\(Self.path(conversationId))/turns/\(APIPath.segment(turnId))/approvals/\(APIPath.segment(callId))"
        let request = try APIRequest.post(path, json: ResolveApprovalBody(allow: allow))
        let dto = try await client.send(request, as: ResolveApprovalDTO.self)
        return ApprovalOutcome(rawValue: dto.outcome) ?? (allow ? .allowed : .denied)
    }

    public func sendMessage(
        conversationId: String,
        text: String,
        idempotencyKey: String
    ) -> AsyncThrowingStream<ChatEvent, any Error> {
        let client = self.client
        let session = self.streamSession
        let path = "\(Self.path(conversationId))/messages"

        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    var apiRequest = try APIRequest.post(path, json: SendMessageBody(text: text))
                        .idempotencyKey(idempotencyKey)
                    apiRequest.timeout = Self.streamIdleTimeout
                    apiRequest.headers["Accept"] = "text/event-stream"

                    let (urlRequest, credential) = try await client.urlRequest(for: apiRequest)
                    let (bytes, response): (URLSession.AsyncBytes, URLResponse)
                    do {
                        (bytes, response) = try await session.bytes(for: urlRequest)
                    } catch {
                        throw APIClient.transportError(error)
                    }

                    guard let http = response as? HTTPURLResponse else {
                        throw APIError.invalidResponse(status: 0)
                    }

                    let contentType = (http.value(forHTTPHeaderField: "Content-Type") ?? "").lowercased()
                    guard http.statusCode == 200, contentType.hasPrefix("text/event-stream") else {
                        var errorData = Data()
                        do {
                            for try await byte in bytes {
                                errorData.append(byte)
                                if errorData.count > 256 * 1024 { break }
                            }
                        } catch {
                            throw APIClient.transportError(error)
                        }
                        // 通过 APIClient 统一解错误并触发 401 登出逻辑
                        _ = try client.decode(
                            ConversationOutDTO.self, data: errorData, response: http, sentWith: credential)
                        throw APIError(
                            code: APIErrorCode.streamInterrupted, message: "连接中断", httpStatus: http.statusCode)
                    }

                    var parser = SSEParser()
                    var lineBytes: [UInt8] = []
                    var finished = false

                    do {
                        for try await byte in bytes {
                            try Task.checkCancellation()
                            if byte == 0x0A {  // '\n' 绝不会出现在多字节 UTF-8 字符内部，按字节切行最安全
                                let line = String(decoding: lineBytes, as: UTF8.self)
                                lineBytes.removeAll(keepingCapacity: true)
                                if let message = parser.pushLine(line), let event = try ChatEventParser.parse(message) {
                                    if case .done = event { finished = true }
                                    continuation.yield(event)
                                }
                            } else {
                                lineBytes.append(byte)
                            }
                        }
                    } catch let error as APIError {
                        throw error
                    } catch is CancellationError {
                        throw CancellationError()
                    } catch {
                        throw APIClient.transportError(error)
                    }

                    let tail = lineBytes.isEmpty ? "" : String(decoding: lineBytes, as: UTF8.self)
                    for message in parser.finish(remainingLine: tail) {
                        if let event = try ChatEventParser.parse(message) {
                            if case .done = event { finished = true }
                            continuation.yield(event)
                        }
                    }

                    if !finished {
                        throw APIError(code: APIErrorCode.streamInterrupted, message: "连接中断", httpStatus: 200)
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in
                task.cancel()
            }
        }
    }

    private static func path(_ id: String) -> String {
        "/api/v1/conversations/\(APIPath.segment(id))"
    }
}
