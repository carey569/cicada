import CicadaApplication
import CicadaDomain
import Foundation
import Testing

@testable import CicadaAdapters

@Suite("登录和设备接口")
struct SessionGatewayTests {
    @Test("登录：发到填的服务器，不带令牌，权限是 app；返回凭据")
    func register() async throws {
        let api = TestClient(replying: .ok(Samples.issuedDevice, status: 201), signedIn: false)
        let credential = try await HTTPSessionGateway(client: api.client).registerDevice(
            server: api.server, password: "pw", name: "Carey 的 iPhone")
        #expect(
            credential
                == Credential(server: api.server, token: "dev_abc123", deviceId: "3", deviceName: "Carey 的 iPhone"))
        let request = try #require(api.requests.first)
        #expect(request.url?.path() == "/api/v1/devices")
        #expect(request.httpMethod == "POST")
        #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
        #expect(request.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
        #expect(api.body()?["password"] as? String == "pw")
        #expect(api.body()?["name"] as? String == "Carey 的 iPhone")
        #expect(api.body()?["scope"] as? String == "app")
    }

    @Test("登录失败的错误码原样抛出")
    func registerErrors() async throws {
        for (status, code) in [(401, "LOGIN_FAILED"), (409, "PASSWORD_NOT_SET"), (429, "LOGIN_THROTTLED")] {
            let api = TestClient(replying: .error(status, code, headers: ["Retry-After": "60"]), signedIn: false)
            let error = await #expect(throws: APIError.self) {
                _ = try await HTTPSessionGateway(client: api.client).registerDevice(
                    server: api.server, password: "x", name: "y")
            }
            #expect(error?.code == code)
            #expect(api.unauthorized.values.isEmpty)
        }
    }

    @Test("登录状态、退出")
    func meAndLogout() async throws {
        let api = TestClient { request in
            request.url?.path() == "/api/v1/auth/me" ? .ok(Samples.me) : .ok("null")
        }
        let gateway = HTTPSessionGateway(client: api.client)
        #expect(try await gateway.currentSession().timeZoneIdentifier == "Asia/Shanghai")
        try await gateway.logout()
        #expect(
            api.requests.map { "\($0.httpMethod ?? "") \($0.url?.path() ?? "")" } == [
                "GET /api/v1/auth/me", "POST /api/v1/auth/logout",
            ])
        #expect(api.requests[1].value(forHTTPHeaderField: "Authorization") == "Bearer tok")
    }

    @Test("设备：列表、撤销、报告自动同步开关")
    func devices() async throws {
        let device =
            #"{"id": "3", "name": "iPhone", "scope": "app", "createdAt": "2026-12-15T02:00:00Z", "lastUsedAt": null, "photoSyncEnabled": true, "photoSyncSeenAt": null, "current": true}"#
        let api = TestClient { request in
            switch request.httpMethod {
            case "GET": .ok(Samples.devices)
            case "PATCH": .ok(device)
            default: .ok("null")
            }
        }
        let gateway = HTTPDevicesGateway(client: api.client)
        #expect(try await gateway.devices().count == 2)
        try await gateway.revoke(deviceId: "1")
        let updated = try await gateway.setPhotoSyncEnabled(true)
        #expect(updated.photoSyncEnabled)
        #expect(updated.isCurrent)
        #expect(
            api.requests.map { "\($0.httpMethod ?? "") \($0.url?.path() ?? "")" } == [
                "GET /api/v1/devices", "DELETE /api/v1/devices/1", "PATCH /api/v1/devices/current",
            ])
        #expect(api.body(2)?["photoSyncEnabled"] as? Bool == true)
    }
}

@Suite("记录接口")
struct RecordsGatewayTests {
    @Test("列表的查询参数：类型和标签重复的键，时间 RFC 3339，状态只在不搜索时发")
    func listParameters() async throws {
        let api = TestClient(replying: .ok(Samples.recordPage))
        let gateway = HTTPRecordsGateway(client: api.client)
        let since = Date(timeIntervalSince1970: 1_797_235_200)
        let page = try await gateway.records(
            RecordQuery(kinds: [.text, .audio], tags: ["跑步", "C++"], since: since, statuses: [.failed], page: 2))
        #expect(page.items.count == 4)
        let first = try #require(api.requests.first?.url)
        #expect(first.path() == "/api/v1/records")
        #expect(
            first.query(percentEncoded: true)
                == "kind=text&kind=audio&tag=%E8%B7%91%E6%AD%A5&tag=C%2B%2B&since=2026-12-14T08%3A00%3A00Z&status=failed&page=2&pageSize=20"
        )

        _ = try await gateway.records(RecordQuery(text: "  开会 ", statuses: [.failed]))
        let search = try #require(api.requests.last?.url)
        #expect(search.query(percentEncoded: true) == "q=%E5%BC%80%E4%BC%9A&page=1&pageSize=20")
        #expect(RecordQuery(text: " ").isSearch == false)
        #expect(RecordQuery(text: "a").page(3).page == 3)
    }

    @Test("详情（正文分段）、重试、采纳建议、修改、删除")
    func operations() async throws {
        let api = TestClient { request in
            switch (request.httpMethod, request.url?.path() ?? "") {
            case ("GET", _): .ok(Samples.pdfDetail)
            case ("DELETE", _): .ok(#"{"remindersCancelled": 1, "remindersKept": 2}"#)
            default: .ok(Samples.textRecord)
            }
        }
        let gateway = HTTPRecordsGateway(client: api.client)
        let detail = try await gateway.record(id: "401")
        #expect(detail.content.nextOffset == 40_000)
        _ = try await gateway.record(id: "401", contentOffset: 40_000)
        #expect(try await gateway.retry(recordId: "101").id == "101")
        _ = try await gateway.acceptSuggestion(recordId: "101", suggestionId: "a1b2c3")
        _ = try await gateway.update(recordId: "101", title: nil, tags: ["工作"])
        #expect(try await gateway.delete(recordId: "101") == RecordDeletion(remindersCancelled: 1, remindersKept: 2))

        let lines = api.requests.map {
            "\($0.httpMethod ?? "") \($0.url?.path() ?? "")\($0.url?.query().map { "?\($0)" } ?? "")"
        }
        #expect(
            lines == [
                "GET /api/v1/records/401",
                "GET /api/v1/records/401?contentOffset=40000",
                "POST /api/v1/records/101/retry",
                "POST /api/v1/records/101/reminder-suggestions/a1b2c3/accept",
                "PATCH /api/v1/records/101",
                "DELETE /api/v1/records/101",
            ])
        let patch = try #require(api.body(4))
        #expect(patch["tags"] as? [String] == ["工作"])
        #expect(patch["title"] == nil, "nil 的字段不发")
    }
}

@Suite("用量接口")
struct UsageGatewayTests {
    @Test("按月查询")
    func monthly() async throws {
        let api = TestClient(replying: .ok(Samples.usageStats))
        let stats = try await HTTPUsageStatsGateway(client: api.client).usageStats(month: "2026-12")
        #expect(stats.currency == "CNY")
        #expect(api.requests.first?.url?.query() == "month=2026-12")
        _ = try await HTTPUsageStatsGateway(client: api.client).usageStats(month: nil)
        #expect(api.requests.last?.url?.query() == nil)
    }
}
