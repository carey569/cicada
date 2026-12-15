import CicadaApplication
import CicadaDomain
import Foundation
import Testing

@testable import CicadaAdapters

private let captured = Date(timeIntervalSince1970: 1_797_228_153)  // 2026-12-14 14:02:33 +08:00
private let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .gmt

private func temporaryDirectory() throws -> URL {
    let url = FileManager.default.temporaryDirectory.appending(
        path: "cicada-capture-\(UUID().uuidString)", directoryHint: .isDirectory)
    try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
    return url
}

private func textCapture(_ id: String, offset: TimeInterval = 0) -> PendingCapture {
    .new(
        id: id, idempotencyKey: "key-\(id)", content: .text("文字 \(id)"), capturedAt: captured.addingTimeInterval(offset)
    )
}

private func fileCapture(_ id: String, caption: String?, takenAt: Date?, offset: TimeInterval = 0) -> PendingCapture {
    let file = CaptureFile(
        storedName: "\(id).heic", uploadName: "IMG_0001.HEIC", mimeType: "image/heic", byteCount: 1234,
        takenAt: takenAt)
    return .new(
        id: id, idempotencyKey: "key-\(id)", content: .file(file, caption: caption),
        capturedAt: captured.addingTimeInterval(offset))
}

@Suite("SQLite 待上传队列")
struct SQLiteCaptureStoreTests {
    @Test("按记下时间读回；文字、文件和状态字段都能原样读回")
    func roundTrip() async throws {
        let store = try SQLiteCaptureStore(url: nil)
        let text = textCapture("b", offset: 5)
        var file = fileCapture("a", caption: "晚饭", takenAt: captured.addingTimeInterval(-60))
        try await store.insert(text)
        try await store.insert(file)
        try await store.insert(fileCapture("c", caption: nil, takenAt: nil, offset: 10))
        #expect(try await store.all().map(\.id) == ["a", "b", "c"])

        try file.markUploading()
        try file.recordFailure(code: "NETWORK_ERROR", now: captured)
        try await store.save(file)
        let all = try await store.all()
        #expect(all[0] == file)
        #expect(all[1] == text)
        #expect(all[2].file?.takenAt == nil)
        if case .file(_, let caption) = all[2].content { #expect(caption == nil) }
    }

    @Test("保存只更新已有的；删除")
    func saveAndDelete() async throws {
        let store = try SQLiteCaptureStore(url: nil)
        try await store.insert(textCapture("a"))
        try await store.delete(id: "a")
        try await store.save(textCapture("a"))
        #expect(try await store.all().isEmpty, "save 不会把删掉的写回来")
        try await store.insert(textCapture("b"))
        await #expect(throws: SQLiteError.self) { try await store.insert(textCapture("b")) }
    }

    @Test("关掉再打开，数据还在")
    func persists() async throws {
        let directory = try temporaryDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let url = directory.appending(path: "captures.sqlite")
        var item = fileCapture("a", caption: "附言", takenAt: captured)
        try item.markUploading()
        do {
            let store = try SQLiteCaptureStore(url: url)
            try await store.insert(item)
        }
        let reopened = try SQLiteCaptureStore(url: url)
        #expect(try await reopened.all() == [item])
    }
}

@Suite("multipart 请求体")
struct MultipartBodyTests {
    @Test("字段在前、文件在后，文件内容原样分块复制")
    func layout() throws {
        let directory = try temporaryDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let source = directory.appending(path: "source.bin")
        let content = Data((0..<(3 << 20)).map { UInt8($0 % 251) })
        try content.write(to: source)
        let destination = directory.appending(path: "body")
        let body = MultipartBody(boundary: "XYZ")
        let size = try body.write(
            fields: [
                .init(name: "caption", value: "晚饭\n两个人"), .init(name: "capturedAt", value: "2026-12-14T14:02:33+08:00"),
            ],
            file: .init(name: "file", fileName: "录音-1.m4a", mimeType: "audio/mp4", url: source),
            to: destination
        )
        let written = try Data(contentsOf: destination)
        #expect(Int64(written.count) == size)
        let head = Data(
            """
            --XYZ\r\nContent-Disposition: form-data; name="caption"\r\n\r\n晚饭\n两个人\r\n\
            --XYZ\r\nContent-Disposition: form-data; name="capturedAt"\r\n\r\n2026-12-14T14:02:33+08:00\r\n\
            --XYZ\r\nContent-Disposition: form-data; name="file"; filename="录音-1.m4a"\r\nContent-Type: audio/mp4\r\n\r\n
            """.utf8)
        let tail = Data("\r\n--XYZ--\r\n".utf8)
        #expect(written.prefix(head.count) == head)
        #expect(written.suffix(tail.count) == tail)
        #expect(written.dropFirst(head.count).dropLast(tail.count) == content)
        #expect(body.contentType == "multipart/form-data; boundary=XYZ")
    }

    @Test("名字里的引号和换行按 HTML 规范转义")
    func escaping() {
        #expect(MultipartBody.escape("a\"b\r\nc.txt") == "a%22b%0D%0Ac.txt")
        let header = MultipartBody(boundary: "B").header(
            name: "file", fileName: "say \"hi\".txt", mimeType: "text/plain")
        #expect(header.contains("filename=\"say %22hi%22.txt\""))
    }
}

@Suite("「记」的接口")
struct CaptureHTTPTests {
    @Test("文件上传的字段：附言（有时）、记下时间、拍摄时间（有时）")
    func uploadFields() {
        let photo = fileCapture("a", caption: "晚饭", takenAt: captured.addingTimeInterval(-3600))
        #expect(
            CaptureRequests.uploadFields(for: photo, timeZone: shanghai) == [
                .init(name: "caption", value: "晚饭"),
                .init(name: "capturedAt", value: "2026-12-14T14:02:33+08:00"),
                .init(name: "takenAt", value: "2026-12-14T13:02:33+08:00"),
            ])
        let plain = fileCapture("b", caption: nil, takenAt: nil)
        #expect(CaptureRequests.uploadFields(for: plain, timeZone: .gmt).map(\.name) == ["capturedAt"])
        #expect(CaptureRequests.uploadFields(for: textCapture("c")).isEmpty)
    }

    @Test("文件上传的请求：路径、类型、幂等键、令牌和 CSRF")
    func uploadRequest() async throws {
        let directory = try temporaryDirectory()
        defer { try? FileManager.default.removeItem(at: directory) }
        let source = directory.appending(path: "a.heic")
        try Data("heic".utf8).write(to: source)
        let item = fileCapture("a", caption: nil, takenAt: nil)
        let request = try CaptureRequests.writeUpload(
            for: item, fileURL: source, to: directory.appending(path: "body"), body: MultipartBody(boundary: "B1"))
        #expect(request.idempotencyKey == "key-a")
        #expect(request.contentType == "multipart/form-data; boundary=B1")

        let api = TestClient(replying: .ok("null"))
        let (urlRequest, credential) = try await api.client.urlRequest(for: request)
        #expect(credential == api.credential)
        #expect(urlRequest.url?.path() == "/api/v1/records/files")
        #expect(urlRequest.httpMethod == "POST")
        #expect(urlRequest.value(forHTTPHeaderField: "Content-Type") == "multipart/form-data; boundary=B1")
        #expect(urlRequest.value(forHTTPHeaderField: "Idempotency-Key") == "key-a")
        #expect(urlRequest.value(forHTTPHeaderField: "Authorization") == "Bearer tok")
        #expect(urlRequest.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1")
        #expect(urlRequest.httpBody == nil, "请求体从文件读")

        #expect(throws: CaptureLocalError.fileMissing) {
            try CaptureRequests.writeUpload(for: textCapture("t"), fileURL: source, to: directory.appending(path: "x"))
        }
    }

    @Test("文字记录：POST /records，带幂等键；新建 201 和重放 200 都解出记录")
    func sendText() async throws {
        for status in [201, 200] {
            let api = TestClient(replying: .ok(Samples.textRecord, status: status))
            let record = try await HTTPCaptureTextSender(client: api.client).send(
                text: "明天下午三点开会", capturedAt: captured, idempotencyKey: "0f8fad5b-d9cb-469f-a165-70867728950e")
            #expect(record.id == "101")
            #expect(record.reminders.map(\.id) == ["55"])
            let request = try #require(api.requests.first)
            #expect(request.httpMethod == "POST")
            #expect(request.url?.path() == "/api/v1/records")
            #expect(request.value(forHTTPHeaderField: "Idempotency-Key") == "0f8fad5b-d9cb-469f-a165-70867728950e")
            #expect(api.body()?["text"] as? String == "明天下午三点开会")
            let sentAt = try #require(api.body()?["capturedAt"] as? String)
            #expect(RFC3339.date(from: sentAt) == captured)
        }
    }

    @Test("文字记录的错误原样抛出，队列据此归类")
    func sendTextErrors() async throws {
        let api = TestClient(replying: .error(413, "PAYLOAD_TOO_LARGE"))
        let error = await #expect(throws: APIError.self) {
            _ = try await HTTPCaptureTextSender(client: api.client).send(
                text: "x", capturedAt: captured, idempotencyKey: "k")
        }
        #expect(error?.code == "PAYLOAD_TOO_LARGE")

        let offline = TestClient(replying: .failure(.notConnectedToInternet))
        let networkError = await #expect(throws: APIError.self) {
            _ = try await HTTPCaptureTextSender(client: offline.client).send(
                text: "x", capturedAt: captured, idempotencyKey: "k")
        }
        #expect(networkError?.isTransient == true)
    }

    @Test("撤销识别出的提醒：DELETE /reminders/{id}?reason=undo")
    func undoReminder() async throws {
        let api = TestClient(replying: .ok("null"))
        try await HTTPReminderUndoGateway(client: api.client).undo(reminderId: "55")
        let request = try #require(api.requests.first)
        #expect(request.httpMethod == "DELETE")
        #expect(request.url?.path() == "/api/v1/reminders/55")
        #expect(request.url?.query() == "reason=undo")
    }
}

@Suite("待上传文件的目录")
struct FileCaptureStoreTests {
    @Test("移进目录、列出文件（不含子目录）、删除")
    func files() throws {
        let root = try temporaryDirectory()
        defer { try? FileManager.default.removeItem(at: root) }
        let store = FileCaptureStore(directory: root.appending(path: "Captures", directoryHint: .isDirectory))
        try FileManager.default.createDirectory(
            at: store.directory.appending(path: "Uploads", directoryHint: .isDirectory),
            withIntermediateDirectories: true)
        let source = root.appending(path: "录音.m4a")
        try Data(repeating: 7, count: 2048).write(to: source)

        #expect(try store.adopt(source, as: "id-1.m4a") == 2048)
        #expect(!FileManager.default.fileExists(atPath: source.path(percentEncoded: false)))
        #expect(store.exists("id-1.m4a"))
        #expect(store.names() == ["id-1.m4a"])
        store.remove("id-1.m4a")
        store.remove("id-1.m4a")
        #expect(!store.exists("id-1.m4a"))
        #expect(store.names().isEmpty)
    }
}
