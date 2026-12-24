import CicadaApplication
import CicadaDomain
import Foundation
import Testing

@testable import CicadaAdapters

extension Samples {
    static let conversationList = #"""
        {
          "items": [
            {
              "id": "10",
              "title": "关于搬家",
              "createdAt": "2026-12-20T08:00:00Z",
              "lastTurnAt": "2026-12-23T09:00:00Z",
              "preview": "你上周记过搬家清单……",
              "turnCount": 3
            },
            {
              "id": "11",
              "title": null,
              "createdAt": "2026-12-23T10:00:00Z",
              "lastTurnAt": null,
              "preview": null,
              "turnCount": 0
            }
          ],
          "total": 2,
          "page": 1,
          "pageSize": 20
        }
        """#

    static let conversationDetail = #"""
        {
          "id": "10",
          "title": "关于搬家",
          "model": { "provider": "deepseek", "name": "deepseek-flash" },
          "createdAt": "2026-12-20T08:00:00Z",
          "lastTurnAt": "2026-12-23T09:00:00Z",
          "hasMoreTurns": true,
          "turns": [
            {
              "id": "100",
              "status": "completed",
              "userText": "搬家清单在哪？",
              "answer": "在记录 [#55] 里记了打包清单。",
              "tools": [{ "name": "search_records", "label": "检索记录", "ok": true }],
              "citations": [
                {
                  "recordId": "55",
                  "kind": "text",
                  "title": "搬家清单",
                  "snippet": "纸箱、胶带、地址变更",
                  "createdAt": "2026-12-18T03:00:00Z"
                }
              ],
              "reminders": [
                {
                  "reminderId": "7",
                  "title": "联系搬家公司",
                  "nextFireAt": "2026-12-25T01:00:00Z",
                  "rrule": null
                }
              ],
              "error": null,
              "startedAt": "2026-12-23T09:00:00Z",
              "finishedAt": "2026-12-23T09:00:04Z",
              "pendingApprovals": []
            }
          ]
        }
        """#
}

@Suite("SSE 增量解析器")
struct SSEParserTests {
    @Test("忽略心跳注释、支持 CRLF、跨块拼接与多行 data")
    func parseStream() throws {
        var parser = SSEParser()
        var buffer = ""
        let chunk1 = ": ping\r\nevent: turn\r\ndata: {\"conversationId\":\"10\",\"turn"
        let chunk2 = "Id\":\"100\"}\r\n\r\nevent: text\ndata: {\"delta\":\"你好\"}\n\n"
        let first = parser.pushChunk(chunk1, buffer: &buffer)
        let second = parser.pushChunk(chunk2, buffer: &buffer)
        let all = first + second + parser.finish(remainingLine: buffer)
        #expect(all.count == 2)
        #expect(try ChatEventParser.parse(all[0]) == .turn(conversationId: "10", turnId: "100"))
        #expect(try ChatEventParser.parse(all[1]) == .text(delta: "你好"))
    }

    @Test("error 事件转成 APIError，未知事件名忽略")
    func errorAndUnknown() throws {
        let unknown = SSEMessage(event: "future_event", data: "{}")
        #expect(try ChatEventParser.parse(unknown) == nil)

        let errMsg = SSEMessage(
            event: "error",
            data: #"{"code":"MODEL_UNAVAILABLE","message":"模型繁忙","requestId":"req-1"}"#
        )
        let thrown = #expect(throws: APIError.self) {
            _ = try ChatEventParser.parse(errMsg)
        }
        #expect(thrown?.code == "MODEL_UNAVAILABLE")
        #expect(thrown?.requestId == "req-1")
    }
}

@Suite("对话接口与 SSE 流")
struct ChatGatewayTests {
    @Test("会话增查、轮次分页、停止生成、确认回应")
    func standardEndpoints() async throws {
        let api = TestClient { request in
            switch (request.httpMethod ?? "", request.url?.path() ?? "") {
            case ("POST", "/api/v1/conversations"):
                .ok(
                    #"{"id":"10","title":null,"model":{"provider":"deepseek","name":"deepseek-flash"},"createdAt":"2026-12-23T08:00:00Z","lastTurnAt":null}"#,
                    status: 201)
            case ("GET", "/api/v1/conversations"):
                .ok(Samples.conversationList)
            case ("GET", "/api/v1/conversations/10"):
                .ok(Samples.conversationDetail)
            case ("POST", "/api/v1/conversations/10/turns/100/cancel"):
                .ok(#"{"turnId":"100","status":"cancelled"}"#)
            case ("POST", "/api/v1/conversations/10/turns/100/approvals/call-1"):
                .ok(#"{"callId":"call-1","outcome":"allowed"}"#)
            default:
                .error(404, "NOT_FOUND")
            }
        }
        let gateway = HTTPChatGateway(client: api.client, streamSession: api.client.session)

        #expect(try await gateway.createConversation() == "10")
        let list = try await gateway.conversations(page: 1)
        #expect(list.items.map(\.title) == ["关于搬家", "新对话"])
        let detail = try await gateway.conversation(id: "10")
        #expect(detail.hasMoreTurns)
        #expect(detail.turns.first?.citations.first?.recordId == "55")
        #expect(detail.turns.first?.reminders.first?.reminderId == "7")

        #expect(try await gateway.cancelTurn(conversationId: "10", turnId: "100") == .cancelled)
        #expect(
            try await gateway.resolveApproval(conversationId: "10", turnId: "100", callId: "call-1", allow: true)
                == .allowed
        )
        #expect(api.body(4)?["allow"] as? Bool == true)
    }

    @Test("SSE 流完整接收 turn / thinking / text / approval / done")
    func sseFlow() async throws {
        let sseBody = """
            event: turn
            data: {"conversationId":"10","turnId":"200"}

            : ping

            event: thinking
            data: {}

            event: tool_start
            data: {"callId":"c1","name":"web_search","label":"正在联网搜索…"}

            event: approval
            data: {"callId":"c1","name":"web_search","question":"要发送吗？","content":"张三","items":[{"text":"张三","kind":"姓名"}],"note":"","timeoutSeconds":120}

            event: approval_end
            data: {"callId":"c1","outcome":"denied"}

            event: tool_end
            data: {"callId":"c1","name":"web_search","ok":false}

            event: text
            data: {"delta":"好的，没有搜索。"}

            event: done
            data: {"messageId":"501","usage":{"inputTokens":12,"cacheHitTokens":0,"outputTokens":8}}

            """
        let api = TestClient(
            replying: .response(
                status: 200,
                body: sseBody,
                headers: ["Content-Type": "text/event-stream; charset=utf-8"]
            )
        )
        let gateway = HTTPChatGateway(client: api.client, streamSession: api.client.session)

        var events: [ChatEvent] = []
        for try await event in gateway.sendMessage(conversationId: "10", text: "搜一下张三", idempotencyKey: "idem-1") {
            events.append(event)
        }
        #expect(events.count == 8)
        #expect(events.first == .turn(conversationId: "10", turnId: "200"))
        #expect(events[6] == .text(delta: "好的，没有搜索。"))
        #expect(api.requests.first?.value(forHTTPHeaderField: "Idempotency-Key") == "idem-1")
        #expect(api.requests.first?.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
    }

    @Test("SSE 流缺少 done 时抛出 STREAM_INTERRUPTED；流前错误抛出对应 APIError")
    func sseErrors() async throws {
        let incomplete = TestClient(
            replying: .response(
                status: 200,
                body: "event: text\ndata: {\"delta\":\"一半\"}\n\n",
                headers: ["Content-Type": "text/event-stream"]
            )
        )
        let g1 = HTTPChatGateway(client: incomplete.client, streamSession: incomplete.client.session)
        let err1 = await #expect(throws: APIError.self) {
            for try await _ in g1.sendMessage(conversationId: "10", text: "hi", idempotencyKey: "k1") {}
        }
        #expect(err1?.code == APIErrorCode.streamInterrupted)

        let conflict = TestClient(replying: .error(409, "TURN_IN_PROGRESS"))
        let g2 = HTTPChatGateway(client: conflict.client, streamSession: conflict.client.session)
        let err2 = await #expect(throws: APIError.self) {
            for try await _ in g2.sendMessage(conversationId: "10", text: "hi", idempotencyKey: "k2") {}
        }
        #expect(err2?.code == "TURN_IN_PROGRESS")
    }
}
