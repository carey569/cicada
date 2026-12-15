import CicadaDomain
import Foundation
import Testing

@testable import CicadaApplication

private let networkError = APIError(code: "NETWORK_ERROR", message: "网络连接失败", httpStatus: 0)
private let serverError = APIError(code: "UNAVAILABLE", message: "Bad Gateway", httpStatus: 502)
private let unauthorized = APIError(code: "UNAUTHENTICATED", message: "未登录", httpStatus: 401)
private let tooLarge = APIError(code: "PAYLOAD_TOO_LARGE", message: "太大", httpStatus: 413)

@Suite("「记」的离线队列")
struct CaptureQueueTests {
    @Test("没登录时只存不传；登录后按记下时间一条条传，先通知界面再删")
    func pausedUntilResume() async throws {
        let h = CaptureHarness()
        await h.observe()
        try await h.queue.enqueueText("第一条")
        h.clock.advance(1)
        try await h.queue.enqueueText("  第二条 \n")
        await h.queue.flush()
        #expect(await h.sender.calls.isEmpty)
        #expect(await h.queue.snapshot().isPaused)
        #expect(await h.queue.snapshot().items.count == 2)

        await h.queue.resume()
        let calls = await h.sender.calls
        #expect(calls.map(\.text) == ["第一条", "第二条"])
        #expect(calls.map(\.capturedAt) == [baseTime, baseTime.addingTimeInterval(1)])
        #expect(Set(calls.map(\.key)).count == 2, "每条记录有自己的幂等键")
        #expect(await h.queue.snapshot().items.isEmpty)
        #expect(await h.store.rows.isEmpty)
        #expect(await h.log.uploaded.map(\.record) == ["r1", "r2"])
        #expect(await h.log.storedWhenUploaded == [true, true])
    }

    @Test("空白内容不收")
    func emptyText() async {
        let h = CaptureHarness()
        await #expect(throws: CaptureLocalError.empty) { try await h.queue.enqueueText(" \n ") }
    }

    @Test("网络错误、5xx 退避，到点由定时器再传，幂等键不变")
    func transientBackoff() async throws {
        let h = CaptureHarness()
        await h.sender.fail(next: networkError, serverError)
        await h.queue.resume()
        let item = try await h.queue.enqueueText("开会")
        await h.queue.flush()

        var current = try #require(await h.item(item.id))
        #expect(current.status == .pending)
        #expect(current.attempts == 1)
        #expect(current.lastErrorCode == "NETWORK_ERROR")
        #expect(h.timer.date == baseTime.addingTimeInterval(2))

        h.clock.advance(1)
        await h.queue.flush()
        #expect(await h.sender.calls.count == 1, "退避期内不传")

        h.clock.advance(1)
        await h.timer.fire()
        current = try #require(await h.item(item.id))
        #expect(current.attempts == 2)
        #expect(current.lastErrorCode == "UNAVAILABLE")
        #expect(h.timer.date == baseTime.addingTimeInterval(2 + 4))

        h.clock.advance(4)
        await h.timer.fire()
        #expect(await h.item(item.id) == nil)
        let keys = await h.sender.calls.map(\.key)
        #expect(keys.count == 3)
        #expect(Set(keys) == [item.idempotencyKey])
        #expect(h.timer.date == nil)
    }

    @Test("退避中的跳过，后面到期的先传")
    func backingOffItemDoesNotBlock() async throws {
        let h = CaptureHarness()
        await h.sender.fail(next: networkError)
        await h.queue.resume()
        let first = try await h.queue.enqueueText("一")
        await h.queue.flush()
        h.clock.advance(1)
        try await h.queue.enqueueText("二")
        await h.queue.flush()
        #expect(await h.sender.calls.map(\.text) == ["一", "二"])
        #expect(await h.queue.snapshot().items.map(\.id) == [first.id])
    }

    @Test("不可重试的错误标为失败；重试后再传")
    func permanentFailure() async throws {
        let h = CaptureHarness()
        await h.sender.fail(next: tooLarge)
        await h.queue.resume()
        let item = try await h.queue.enqueueText("很长的内容")
        await h.queue.flush()
        let failed = try #require(await h.item(item.id))
        #expect(failed.status == .failed)
        #expect(failed.lastErrorCode == "PAYLOAD_TOO_LARGE")
        #expect(h.timer.date == nil)
        #expect(await h.store.rows[item.id]?.status == .failed, "存盘了")

        await h.queue.retry(id: item.id)
        await h.queue.flush()
        #expect(await h.item(item.id) == nil)
        #expect(await h.sender.calls.count == 2)
    }

    @Test("401 暂停整个队列，登录后继续")
    func unauthorizedPauses() async throws {
        let h = CaptureHarness()
        await h.sender.fail(next: unauthorized)
        await h.queue.resume()
        let first = try await h.queue.enqueueText("一")
        await h.queue.flush()
        h.clock.advance(1)
        try await h.queue.enqueueText("二")
        await h.queue.flush()

        let snapshot = await h.queue.snapshot()
        #expect(snapshot.isPaused)
        #expect(snapshot.items.count == 2)
        let waiting = try #require(snapshot.items.first { $0.id == first.id })
        #expect(waiting.isWaitingForLogin)
        #expect(waiting.attempts == 0)
        #expect(await h.sender.calls.count == 1)

        await h.queue.resume()
        #expect(await h.queue.snapshot().items.isEmpty)
        #expect(await h.sender.calls.map(\.text) == ["一", "一", "二"])
    }

    @Test("文件交给后台上传：一次一条，结果回来再传下一条")
    func fileUploadsOneAtATime() async throws {
        let h = CaptureHarness()
        await h.observe()
        await h.queue.resume()
        let first = try await h.enqueueFile("录音-20261215-142233.m4a", caption: "  会议录音 ")
        h.clock.advance(1)
        let second = try await h.enqueueFile("IMG_0001.HEIC", mime: "image/heic")
        h.clock.advance(1)
        try await h.queue.enqueueText("文字")
        await h.queue.flush()

        #expect(
            first.content
                == .file(
                    CaptureFile(
                        storedName: "id-1.m4a", uploadName: "录音-20261215-142233.m4a", mimeType: "audio/mp4",
                        byteCount: 100,
                        takenAt: nil), caption: "会议录音"))
        #expect(await h.uploader.started.map(\.id) == [first.id])
        #expect(await h.uploader.started.first?.token == "1")
        #expect(await h.uploader.started.first?.url.lastPathComponent == "id-1.m4a")
        #expect(await h.sender.calls.isEmpty, "文件在传时不传下一条")

        await h.queue.handleProgress(id: first.id, token: "1", fraction: 0.37)
        await h.queue.handleProgress(id: first.id, token: "9", fraction: 0.9)
        #expect(await h.queue.snapshot().progress == [first.id: 0.37])

        await h.queue.handleUploadResult(id: first.id, token: "1", result: .created(capturedRecord(id: "201")))
        #expect(!h.files.exists("id-1.m4a"))
        #expect(await h.uploader.started.map(\.id) == [first.id, second.id])

        await h.queue.handleUploadResult(id: second.id, token: "1", result: .created(capturedRecord(id: "202")))
        #expect(await h.sender.calls.map(\.text) == ["文字"])
        #expect(await h.queue.snapshot().items.isEmpty)
        #expect(h.files.names().isEmpty)
        #expect(await h.log.uploaded.map(\.record) == ["201", "202", "r1"])
    }

    @Test("后台上传失败按错误归类；没交给系统时也一样")
    func fileUploadFailures() async throws {
        let h = CaptureHarness()
        await h.queue.resume()
        let item = try await h.enqueueFile("a.m4a")
        await h.queue.flush()
        await h.queue.handleUploadResult(id: item.id, token: "1", result: .failed(serverError))
        var current = try #require(await h.item(item.id))
        #expect(current.status == .pending)
        #expect(current.attempts == 1)

        await h.uploader.setStartError(APIError.notSignedIn)
        h.clock.advance(2)
        await h.timer.fire()
        current = try #require(await h.item(item.id))
        #expect(current.isWaitingForLogin)
        #expect(await h.queue.snapshot().isPaused)
    }

    @Test("过期的失败结果不管；旧的那次先成功时以它为准，取消新的")
    func staleResults() async throws {
        let h = CaptureHarness()
        await h.queue.resume()
        let item = try await h.enqueueFile("a.m4a")
        await h.queue.flush()
        // 结果丢了：系统里已经没有这次上传，重新排队再传一次。
        await h.uploader.finish(item.id)
        await h.queue.flush()
        #expect(await h.uploader.started.map(\.token) == ["1", "2"])

        await h.queue.handleUploadResult(id: item.id, token: "1", result: .failed(networkError))
        #expect(await h.item(item.id)?.status == .uploading)
        #expect(await h.item(item.id)?.attempts == 0)

        await h.queue.handleUploadResult(id: item.id, token: "1", result: .created(capturedRecord(id: "301")))
        #expect(await h.item(item.id) == nil)
        #expect(await h.uploader.cancelled == [item.id])
    }

    @Test("重启：系统里还在传的保持上传中，不在的重新排队；清掉没人要的文件")
    func restart() async throws {
        let h = CaptureHarness()
        func file(_ id: String, _ ext: String) -> CaptureContent {
            .file(
                CaptureFile(
                    storedName: "\(id).\(ext)", uploadName: "x.\(ext)", mimeType: "audio/mp4", byteCount: 1,
                    takenAt: nil), caption: nil)
        }
        func row(_ id: String, _ status: CaptureStatus, offset: TimeInterval, ext: String = "m4a") -> PendingCapture {
            PendingCapture(
                id: id, idempotencyKey: "k-\(id)", content: file(id, ext),
                capturedAt: baseTime.addingTimeInterval(offset), status: status, attempts: 0, nextAttemptAt: nil,
                lastErrorCode: nil, uploadCount: status == .uploading ? 1 : 0, recordId: nil)
        }
        await h.store.insert(row("b", .uploading, offset: 2, ext: "jpg"))
        await h.store.insert(row("a", .uploading, offset: 1))
        await h.store.insert(row("c", .done, offset: 3))
        for name in ["a.m4a", "b.jpg", "c.m4a", "orphan.tmp"] { h.files.add(name) }
        await h.uploader.setActive(["a"])

        await h.queue.start()
        let snapshot = await h.queue.snapshot()
        #expect(snapshot.items.map(\.id) == ["a", "b"])
        #expect(snapshot.items.map(\.status) == [.uploading, .pending])
        #expect(await h.store.rows["b"]?.status == .pending)
        #expect(await h.store.rows["c"] == nil)
        #expect(Set(h.files.names()) == ["a.m4a", "b.jpg"])
        #expect(await h.uploader.leftoversKept == ["a"])

        await h.queue.resume()
        #expect(await h.uploader.started.isEmpty, "a 还在传，b 等它")
        await h.queue.handleUploadResult(id: "a", token: "1", result: .created(capturedRecord(id: "1")))
        #expect(await h.uploader.started.map(\.id) == ["b"])
        #expect(await h.uploader.started.first?.token == "2")
    }

    @Test("删除正在传的文件：取消上传，接着传下一条")
    func removeInFlight() async throws {
        let h = CaptureHarness()
        await h.queue.resume()
        let first = try await h.enqueueFile("a.m4a")
        h.clock.advance(1)
        try await h.queue.enqueueText("下一条")
        await h.queue.flush()

        await h.queue.remove(id: first.id)
        await h.queue.flush()
        #expect(await h.uploader.cancelled == [first.id])
        #expect(!h.files.exists("id-1.m4a"))
        #expect(await h.store.rows[first.id] == nil)
        #expect(await h.sender.calls.map(\.text) == ["下一条"])

        await h.queue.handleUploadResult(id: first.id, token: "1", result: .failed(CancellationError()))
        #expect(await h.queue.snapshot().items.isEmpty)
    }

    @Test("退出登录：取消上传，上传中的回到待上传，不算失败次数")
    func pauseCancels() async throws {
        let h = CaptureHarness()
        await h.queue.resume()
        let file = try await h.enqueueFile("a.m4a")
        await h.queue.flush()
        await h.queue.pause()
        #expect(await h.uploader.cancelAllCount == 1)
        let interrupted = try #require(await h.item(file.id))
        #expect(interrupted.status == .pending)
        #expect(interrupted.attempts == 0)
        await h.queue.handleUploadResult(id: file.id, token: "1", result: .failed(CancellationError()))
        #expect(await h.item(file.id)?.status == .pending)

        // 文字请求在路上时退出：请求被取消。
        await h.queue.remove(id: file.id)
        await h.sender.setHold(true)
        let text = try await h.queue.enqueueText("在路上")
        let resuming = Task { await h.queue.resume() }
        await eventually { await h.item(text.id)?.status == .uploading }
        await h.queue.pause()
        await resuming.value
        let pending = try #require(await h.item(text.id))
        #expect(pending.status == .pending)
        #expect(pending.attempts == 0)
        #expect(await h.sender.calls.count == 1)
    }

    @Test("没网时不传，网络恢复后再传")
    func offline() async throws {
        let h = CaptureHarness()
        h.network.set(false)
        await h.queue.resume()
        let item = try await h.queue.enqueueText("地铁里记的")
        await h.queue.flush()
        #expect(await h.sender.calls.isEmpty)
        #expect(await h.item(item.id)?.attempts == 0)

        h.network.set(true)
        await h.queue.flush()
        #expect(await h.item(item.id) == nil)
    }

    @Test("本机文件不见了：标为失败")
    func missingFile() async throws {
        let h = CaptureHarness()
        let item = try await h.enqueueFile("a.m4a")
        h.files.remove("id-1.m4a")
        await h.queue.resume()
        let failed = try #require(await h.item(item.id))
        #expect(failed.status == .failed)
        #expect(failed.lastErrorCode == CaptureErrorCode.localFileMissing)
        #expect(await h.uploader.started.isEmpty)
    }

    @Test("超过 50 MB 的文件不收，临时文件删掉")
    func fileTooLarge() async throws {
        let h = CaptureHarness()
        h.files.sourceSizes.withLock { $0["src-big.mov"] = CaptureLimits.maxFileBytes + 1 }
        await #expect(throws: CaptureLocalError.fileTooLarge) {
            try await h.enqueueFile("big.mov", mime: "video/quicktime")
        }
        #expect(h.files.names().isEmpty)
        #expect(await h.queue.snapshot().items.isEmpty)
    }

    @Test("错误归类")
    func classify() {
        #expect(CaptureQueue.classify(CancellationError()) == .interrupted)
        #expect(CaptureQueue.classify(unauthorized) == .unauthorized)
        #expect(CaptureQueue.classify(tooLarge) == .failure(code: "PAYLOAD_TOO_LARGE"))
        #expect(CaptureQueue.classify(CaptureLocalError.fileMissing) == .failure(code: "LOCAL_FILE_MISSING"))
        #expect(CaptureQueue.classify(CocoaError(.fileWriteOutOfSpace)) == .failure(code: "LOCAL_ERROR"))
    }
}
