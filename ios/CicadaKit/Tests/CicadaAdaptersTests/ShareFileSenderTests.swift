import CicadaApplication
import CicadaDomain
import Foundation
import Testing

@testable import CicadaAdapters

private let sampleRecordJSON = Samples.textRecord

@Suite("分享扩展文件上传")
struct ShareFileSenderTests {
    @Test("流式上传文件：发送正确的请求头、multipart 字段与文件内容，并清理临时请求体")
    func uploadsMultipartAndCleansTempFile() async throws {
        let server = MockServer.start(replying: .ok(sampleRecordJSON))
        let credential = Credential(server: server, token: "tok-share", deviceId: "dev-1", deviceName: "iPhone")
        let client = APIClient(credentials: FixedCredentials(credential), session: MockServer.session())

        let tempDir = FileManager.default.temporaryDirectory.appending(
            path: "cicada-share-test-\(UUID().uuidString)",
            directoryHint: .isDirectory
        )
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tempDir) }

        let fileURL = tempDir.appending(path: "IMG_1001.jpg", directoryHint: .notDirectory)
        try Data("fake-jpeg-bytes".utf8).write(to: fileURL)

        let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .gmt
        let capturedAt = Date(timeIntervalSince1970: 1_798_096_800)  // 2026-12-24 15:20:00 +08:00
        let takenAt = capturedAt.addingTimeInterval(-3600)
        let sender = HTTPShareFileSender(client: client, timeZone: shanghai, temporaryDirectory: tempDir)

        let record = try await sender.send(
            ShareFileUpload(
                fileURL: fileURL,
                fileName: "IMG_1001.jpg",
                mimeType: "image/jpeg",
                caption: "  微信保存的图 ",
                capturedAt: capturedAt,
                takenAt: takenAt,
                idempotencyKey: "share-idem-1"
            )
        )

        #expect(record.id == "101")
        let requests = MockServer.requests(to: server)
        #expect(requests.count == 1)
        let req = try #require(requests.first)
        #expect(req.httpMethod == "POST")
        #expect(req.url?.path() == "/api/v1/records/files")
        #expect(req.value(forHTTPHeaderField: "Authorization") == "Bearer tok-share")
        #expect(req.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
        #expect(req.value(forHTTPHeaderField: "Idempotency-Key") == "share-idem-1")
        #expect(req.value(forHTTPHeaderField: "Content-Type")?.hasPrefix("multipart/form-data; boundary=") == true)

        let body = String(decoding: req.httpBody ?? Data(), as: UTF8.self)
        #expect(body.contains("name=\"caption\"\r\n\r\n微信保存的图\r\n"))
        #expect(body.contains("name=\"capturedAt\""))
        #expect(body.contains("name=\"takenAt\""))
        #expect(body.contains("filename=\"IMG_1001.jpg\""))
        #expect(body.contains("Content-Type: image/jpeg"))
        #expect(body.contains("fake-jpeg-bytes"))

        // 临时 multipart 文件已清理，只剩下原文件。
        let remaining = try FileManager.default.contentsOfDirectory(atPath: tempDir.path(percentEncoded: false))
        #expect(remaining == ["IMG_1001.jpg"])
    }

    @Test("文件不存在时抛出 localFileMissing")
    func missingFileThrows() async throws {
        let server = MockServer.start(replying: .ok(sampleRecordJSON))
        let credential = Credential(server: server, token: "tok-share", deviceId: "dev-1", deviceName: "iPhone")
        let client = APIClient(credentials: FixedCredentials(credential), session: MockServer.session())
        let sender = HTTPShareFileSender(client: client)

        await #expect(throws: CaptureLocalError.fileMissing) {
            _ = try await sender.send(
                ShareFileUpload(
                    fileURL: FileManager.default.temporaryDirectory.appending(path: "does-not-exist-\(UUID()).jpg"),
                    fileName: "a.jpg",
                    mimeType: "image/jpeg",
                    capturedAt: Date(),
                    idempotencyKey: "k-1"
                )
            )
        }
    }
}

private struct FixedCredentials: CredentialProvider {
    let credential: Credential?

    init(_ credential: Credential?) {
        self.credential = credential
    }

    func load() async throws -> Credential? {
        credential
    }
}
