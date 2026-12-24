import CicadaApplication
import CicadaDomain
import Foundation
import Testing

@testable import CicadaAdapters

@Suite("Phase 1 自进化接口")
struct EvolutionGatewayTests {
    @Test("读取画像、提交反馈与列出进化日志")
    func profileAndFeedback() async throws {
        let server = MockServer.start { req in
            switch req.url?.path() {
            case "/api/v1/profile":
                return .ok(
                    """
                    {
                      "id": "1",
                      "version": 3,
                      "createdAt": "2026-12-24T15:30:00Z",
                      "createdBy": "nightly",
                      "reason": "每日根据记忆重建",
                      "diffMd": null,
                      "sections": [
                        {
                          "key": "work",
                          "title": "工作与项目",
                          "body": "- 正在开发 Cicada [m:7]",
                          "locked": false,
                          "items": [{"text": "正在开发 Cicada", "memoryIds": ["7"]}]
                        }
                      ]
                    }
                    """
                )
            case "/api/v1/feedback":
                return .ok(#"{"feedbackId":"12"}"#, status: 201)
            default:
                return .error(404, "NOT_FOUND")
            }
        }
        let cred = Credential(server: server, token: "tok", deviceId: "d1", deviceName: "iPhone")
        let client = APIClient(credentials: StaticCreds(cred), session: MockServer.session())
        let gateway = HTTPEvolutionGateway(client: client)

        let profile = try await gateway.getProfile()
        #expect(profile.version == 3)
        #expect(profile.sections.first?.items.first?.text == "正在开发 Cicada")

        try await gateway.submitFeedback(targetType: "message", targetId: "99", value: 1, comment: nil)
        let reqs = MockServer.requests(to: server)
        #expect(reqs.count == 2)
        #expect(reqs[1].httpMethod == "POST")
        #expect(reqs[1].value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
    }
}

private struct StaticCreds: CredentialProvider {
    let cred: Credential?
    init(_ cred: Credential?) { self.cred = cred }
    func load() async throws -> Credential? { cred }
}
