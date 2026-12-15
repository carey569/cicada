import CicadaApplication
import CicadaDomain
import Foundation
import Synchronization
import Testing

@testable import CicadaAdapters

/// 描述文件里包着的 plist（Xcode 免费签名生成的样子，删掉了证书和设备列表）。
private let profilePlist = """
    <?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
    <plist version="1.0">
    <dict>
    \t<key>AppIDName</key>
    \t<string>XC ai cicada local sync</string>
    \t<key>CreationDate</key>
    \t<date>2026-12-15T07:29:00Z</date>
    \t<key>Entitlements</key>
    \t<dict>
    \t\t<key>application-identifier</key>
    \t\t<string>ABCDE12345.ai.cicada.local.sync</string>
    \t\t<key>get-task-allow</key>
    \t\t<true/>
    \t</dict>
    \t<key>ExpirationDate</key>
    \t<date>2026-12-22T07:29:00Z</date>
    \t<key>Name</key>
    \t<string>iOS Team Provisioning Profile: ai.cicada.local.sync</string>
    \t<key>ProvisionsAllDevices</key>
    \t<false/>
    \t<key>TeamName</key>
    \t<string>Carey Chen</string>
    \t<key>TimeToLive</key>
    \t<integer>7</integer>
    \t<key>Version</key>
    \t<integer>1</integer>
    </dict>
    </plist>
    """

/// 模拟 CMS 签名：plist 前后是二进制的 DER 数据（含 0 字节和不是 UTF-8 的字节）。
private func signedProfile(_ plist: String) -> Data {
    var data = Data([0x30, 0x80, 0x06, 0x09, 0x2A, 0x86, 0x48, 0x86, 0xF7, 0x0D, 0x01, 0x07, 0x02, 0xA0, 0x80, 0x00])
    data.append(Data(plist.utf8))
    data.append(Data([0x00, 0x00, 0xA0, 0x82, 0x0B, 0xFF, 0xFE, 0x3C, 0x2F, 0x00]))
    return data
}

@Suite("描述文件")
struct ProvisioningProfileTests {
    @Test("从 CMS 包着的数据里取出到期时间")
    func parse() throws {
        let profile = try #require(ProvisioningProfile.parse(signedProfile(profilePlist)))
        #expect(profile.expirationDate == Date(timeIntervalSince1970: 1_797_924_540))
        #expect(profile.creationDate == Date(timeIntervalSince1970: 1_797_319_740))
        #expect(profile.name == "iOS Team Provisioning Profile: ai.cicada.local.sync")
        #expect(profile.teamName == "Carey Chen")
        #expect(profile.expiry == SigningExpiry(expiresAt: profile.expirationDate))
    }

    @Test("没有 plist、plist 不完整、没有到期时间时为 nil")
    func invalid() {
        #expect(ProvisioningProfile.parse(Data()) == nil)
        #expect(ProvisioningProfile.parse(Data([0x30, 0x82, 0x00, 0x01])) == nil)
        let truncated = String(profilePlist.prefix(while: { $0 != "E" }))
        #expect(ProvisioningProfile.parse(signedProfile(truncated)) == nil)
        let noExpiry = profilePlist.replacingOccurrences(of: "<key>ExpirationDate</key>", with: "<key>Other</key>")
        #expect(ProvisioningProfile.parse(signedProfile(noExpiry)) == nil)
    }

    @Test("读文件；App 包里没有时为 nil（模拟器、测试）")
    func load() throws {
        let url = URL.temporaryDirectory.appending(path: "profile-\(UUID().uuidString).mobileprovision")
        try signedProfile(profilePlist).write(to: url)
        defer { try? FileManager.default.removeItem(at: url) }
        #expect(ProvisioningProfile.load(contentsOf: url)?.teamName == "Carey Chen")
        #expect(ProvisioningProfile.load(contentsOf: url.appendingPathExtension("missing")) == nil)
        #expect(ProvisioningProfile.load(from: .main) == nil)
    }
}

/// 收到的进度。
private final class ProgressLog: Sendable {
    private let items = Mutex<[ExportProgress]>([])

    var values: [ExportProgress] { items.withLock { $0 } }

    func record(_ progress: ExportProgress) {
        items.withLock { $0.append(progress) }
    }
}

/// 每个测试自己的导出目录。
private func exportDirectory() -> URL {
    URL.temporaryDirectory.appending(path: "export-test-\(UUID().uuidString)", directoryHint: .isDirectory)
}

private func files(in directory: URL) -> [String] {
    ((try? FileManager.default.contentsOfDirectory(atPath: directory.path())) ?? []).sorted()
}

@Suite("数据导出")
struct DataExporterTests {
    private let zip = "PK\u{3}\u{4}这是一个假的压缩包"

    @Test("带密码 POST，边收边写进文件，用服务器给的文件名")
    func success() async throws {
        let api = TestClient(
            replying: .response(
                status: 200, body: zip,
                headers: [
                    "Content-Type": "application/zip",
                    "Content-Disposition":
                        #"attachment; filename="cicada-export-20261215-103000.zip"; filename*=UTF-8''cicada-export-20261215-103000.zip"#,
                ]))
        let directory = exportDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let log = ProgressLog()

        let archive = try await HTTPDataExporter(client: api.client).export(password: "pw", into: directory) {
            log.record($0)
        }

        #expect(archive.fileName == "cicada-export-20261215-103000.zip")
        #expect(archive.byteCount == Int64(zip.utf8.count))
        #expect(try Data(contentsOf: archive.url) == Data(zip.utf8))
        #expect(files(in: directory) == ["cicada-export-20261215-103000.zip"], "不留下 .part 文件")
        #expect(log.values.last == ExportProgress(receivedBytes: archive.byteCount, expectedBytes: archive.byteCount))

        let request = try #require(api.requests.first)
        #expect(request.httpMethod == "POST")
        #expect(request.url?.path() == "/api/v1/exports")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer tok")
        #expect(request.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
        #expect(request.timeoutInterval == HTTPDataExporter.idleTimeout)
        #expect(api.body()?["password"] as? String == "pw")
    }

    @Test("密码不正确：抛出 LOGIN_FAILED，不回到登录页，不留文件")
    func wrongPassword() async throws {
        let api = TestClient(replying: .error(401, "LOGIN_FAILED"))
        let directory = exportDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let error = await #expect(throws: APIError.self) {
            _ = try await HTTPDataExporter(client: api.client).export(password: "x", into: directory) { _ in }
        }
        #expect(error?.code == "LOGIN_FAILED")
        #expect(error.map(ErrorMessages.message(for:)) == "密码不正确")
        #expect(api.unauthorized.values.isEmpty)
        #expect(files(in: directory).isEmpty)
    }

    @Test("令牌失效：通知会话；尝试太多：带等待时间")
    func otherErrors() async throws {
        let revoked = TestClient(replying: .error(401, "UNAUTHENTICATED"))
        await #expect(throws: APIError.self) {
            _ = try await HTTPDataExporter(client: revoked.client).export(password: "x", into: exportDirectory()) { _ in
            }
        }
        #expect(revoked.unauthorized.values == ["tok"])

        let throttled = TestClient(replying: .error(429, "LOGIN_THROTTLED", headers: ["Retry-After": "120"]))
        let error = await #expect(throws: APIError.self) {
            _ = try await HTTPDataExporter(client: throttled.client).export(password: "x", into: exportDirectory()) {
                _ in
            }
        }
        #expect(error?.retryAfter == 120)
    }

    @Test("没连上：NETWORK_ERROR")
    func offline() async throws {
        let api = TestClient(replying: .failure(.notConnectedToInternet))
        let directory = exportDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let error = await #expect(throws: APIError.self) {
            _ = try await HTTPDataExporter(client: api.client).export(password: "x", into: directory) { _ in }
        }
        #expect(error?.code == "NETWORK_ERROR")
        #expect(files(in: directory).isEmpty)
    }

    @Test("取消：抛出 CancellationError，不留文件")
    func cancel() async throws {
        let api = TestClient(replying: .response(status: 200, body: zip, headers: [:]))
        let directory = exportDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let exporter = HTTPDataExporter(client: api.client)
        let task = Task {
            while !Task.isCancelled { await Task.yield() }
            return try await exporter.export(password: "x", into: directory) { _ in }
        }
        task.cancel()
        await #expect(throws: CancellationError.self) { _ = try await task.value }
        #expect(files(in: directory).isEmpty)
    }

    @Test("文件名：优先 filename*，只留最后一段，取不到时用默认的")
    func fileName() {
        #expect(
            HTTPDataExporter.fileName(
                contentDisposition: #"attachment; filename="a.zip"; filename*=UTF-8''%E5%AF%BC%E5%87%BA.zip"#)
                == "导出.zip")
        #expect(HTTPDataExporter.fileName(contentDisposition: #"attachment; filename="b.zip""#) == "b.zip")
        #expect(HTTPDataExporter.fileName(contentDisposition: "attachment; filename=c.zip; size=3") == "c.zip")
        #expect(HTTPDataExporter.fileName(contentDisposition: #"attachment; filename="../../etc/d.zip""#) == "d.zip")
        #expect(HTTPDataExporter.fileName(contentDisposition: #"attachment; filename=".hidden.zip""#) == "hidden.zip")
        #expect(HTTPDataExporter.fileName(contentDisposition: "attachment") == "cicada-export.zip")
        #expect(HTTPDataExporter.fileName(contentDisposition: #"attachment; filename="..""#) == "cicada-export.zip")
        #expect(HTTPDataExporter.fileName(contentDisposition: nil) == "cicada-export.zip")
    }
}
