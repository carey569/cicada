import CicadaApplication
import CicadaDomain
import Foundation
import Synchronization
import Testing

@Suite("同步用例")
struct SyncEngineTests {
    @Test("没登录、没打开开关时什么都不做")
    func blockedUntilReady() async throws {
        let notSignedIn = Harness(signedIn: false)
        try await notSignedIn.engine.setEnabled(true)
        #expect(await notSignedIn.engine.run(mode: .untilIdle) == .blocked(.notSignedIn))

        let disabled = Harness()
        await disabled.seed(["a": 10])
        #expect(await disabled.engine.run(mode: .untilIdle) == .blocked(.disabled))
        #expect(await disabled.library.fullScans == 0)
        #expect(try await disabled.engine.snapshot().phase == .paused)
    }

    @Test("首次同步：全量扫描、问服务器、导出、交给系统上传")
    func firstRun() async throws {
        let h = Harness()
        await h.seed(["old": -86_400, "new": 60, "known": -10])
        await h.api.setKnown(["k-known"])
        try await h.engine.setEnabled(true)

        #expect(await h.engine.run(mode: .untilIdle) == .idle)

        #expect(await h.status("known") == .done)
        #expect(await h.status("old") == .uploading)
        #expect(await h.status("new") == .uploading)
        let jobs = await h.uploader.jobs
        #expect(jobs.map(\.key) == ["k-new", "k-old"])
        #expect(jobs.first { $0.key == "k-old" }?.isBackfill == true)
        #expect(jobs.first { $0.key == "k-new" }?.isBackfill == false)
        #expect(jobs.first?.takenAt == baseTime.addingTimeInterval(60))
        #expect(await h.api.lookups == [["k-new", "k-known", "k-old"]])

        let snapshot = try await h.engine.snapshot()
        #expect(snapshot.phase == .uploading)
        #expect(snapshot.total == 3)
        #expect(snapshot.done == 1)
        #expect(snapshot.uploading == 2)
    }

    @Test("上传结果：完成删缓存，拒收跳过，可重试的退避后重传")
    func uploadResults() async throws {
        let h = Harness()
        await h.seed(["a": 1, "b": 2, "c": 3])
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        #expect(h.cache.contains("k-a.heic"))

        await h.engine.handleUploadResult(key: "k-a", outcome: .uploaded(.created, recordId: "7"))
        await h.engine.handleUploadResult(key: "k-b", outcome: .rejected(code: "FILE_TOO_LARGE", message: "太大"))
        await h.engine.handleUploadResult(key: "k-c", outcome: .retryable(reason: "502"))

        #expect(await h.status("a") == .done)
        #expect(await h.store.item(forKey: "k-a")?.recordId == "7")
        #expect(!h.cache.contains("k-a.heic"))
        #expect(await h.status("b") == .skipped)
        #expect(!h.cache.contains("k-b.heic"))
        #expect(await h.status("c") == .exported)
        #expect(h.cache.contains("k-c.heic"))
        #expect(try await h.engine.snapshot().lastSuccessAt == baseTime)

        await h.uploader.setActive([])
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.uploader.jobs.count == 3, "退避期内不重传")

        h.clock.advance(10)
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.uploader.jobs.count == 4)
        #expect(await h.status("c") == .uploading)
    }

    @Test("重试次数用完进入 failed，手动重试后重新排队")
    func failedAndRetry() async throws {
        let h = Harness(retryPolicy: RetryPolicy(maxAttempts: 1, baseDelay: 1, maxDelay: 1))
        await h.seed(["a": 1])
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        await h.engine.handleUploadResult(key: "k-a", outcome: .retryable(reason: "500"))
        #expect(await h.status("a") == .failed)
        #expect(!h.cache.contains("k-a.heic"))
        #expect(try await h.engine.problems().map(\.key) == ["k-a"])

        #expect(try await h.engine.retryFailed() == 1)
        #expect(await h.status("a") == .pending)
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.status("a") == .uploading)
    }

    @Test("令牌失效：暂停同步、取消上传，重新登录后继续")
    func unauthorized() async throws {
        let h = Harness()
        await h.seed(["a": 1, "b": 2])
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)

        await h.engine.handleUploadResult(key: "k-a", outcome: .unauthorized)
        #expect(await h.uploader.cancelCount == 1)
        #expect(await h.status("a") == .exported)
        #expect(try await h.engine.snapshot().phase == .needsReauth)
        #expect(await h.engine.run(mode: .untilIdle) == .blocked(.needsReauth))

        await h.engine.sessionIsActive(testCredential)
        #expect(try await h.engine.settings().needsReauth == false)
    }

    @Test("令牌失效时通知 App")
    func unauthorizedHandler() async throws {
        let h = Harness()
        let calls = ProgressLog()
        await h.engine.setUnauthorizedHandler { calls.append(1) }
        await h.seed(["a": 1])
        await h.api.setLookupError(CicadaAPIError.unauthorized)
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        await h.engine.handleUploadResult(key: "k-a", outcome: .unauthorized)
        #expect(calls.values.count == 2)
    }

    @Test("查询时令牌失效也会暂停")
    func unauthorizedDuringLookup() async throws {
        let h = Harness()
        await h.seed(["a": 1])
        await h.api.setLookupError(CicadaAPIError.unauthorized)
        try await h.engine.setEnabled(true)
        #expect(await h.engine.run(mode: .untilIdle) == .blocked(.needsReauth))
        #expect(try await h.engine.settings().needsReauth)
        #expect(await h.engine.verifyCredential() == false)
    }

    @Test("不在 Wi-Fi 下只扫描，不查询、不导出")
    func waitsForWiFi() async throws {
        let h = Harness()
        await h.seed(["a": 1])
        h.network.set(false)
        try await h.engine.setEnabled(true)
        #expect(await h.engine.run(mode: .untilIdle) == .blocked(.waitingForWiFi))
        #expect(await h.status("a") == .pending)
        #expect(await h.api.lookups.isEmpty)
        #expect(try await h.engine.snapshot().phase == .waitingForWiFi)
    }

    @Test("没有新照片也向服务器报到一次（服务器靠它发现同步停了）；不在 Wi-Fi 下不报到")
    func reportsInEveryRun() async throws {
        let h = Harness()
        await h.seed(["a": 1])
        try await h.engine.setEnabled(true)
        #expect(await h.engine.run(mode: .untilIdle) == .idle)
        #expect(await h.api.lookups == [["k-a"]])  // 查询本身就是报到，不再多发

        #expect(await h.engine.run(mode: .untilIdle) == .idle)
        #expect(await h.api.lookups == [["k-a"], []])

        h.network.set(false)
        #expect(await h.engine.run(mode: .untilIdle) == .blocked(.waitingForWiFi))
        #expect(await h.api.lookups == [["k-a"], []])
    }

    @Test("缓存满了就停，传完一张再导出下一张")
    func cacheLimit() async throws {
        let limits = SyncLimits(maxCachedFiles: 2, maxCachedBytes: 1 << 30, lookupBatchSize: 500, recentOnlyCount: 20)
        let h = Harness(limits: limits)
        await h.seed(["a": 1, "b": 2, "c": 3])
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.library.exportCount == 2)
        #expect(await h.status("a") == .pending)

        await h.engine.handleUploadResult(key: "k-c", outcome: .uploaded(.created, recordId: nil))
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.library.exportCount == 3)
        #expect(await h.status("a") == .uploading)
    }

    @Test("drain 模式一直等到全部传完")
    func drainWaitsForUploads() async throws {
        let limits = SyncLimits(maxCachedFiles: 1, maxCachedBytes: 1 << 30, lookupBatchSize: 500, recentOnlyCount: 20)
        let h = Harness(limits: limits)
        await h.seed(["a": 1, "b": 2, "c": 3])
        let engine = h.engine
        await h.uploader.setAutoComplete { key in
            await engine.handleUploadResult(key: key, outcome: .uploaded(.created, recordId: nil))
        }
        try await h.engine.setEnabled(true)
        let progress = ProgressLog()
        #expect(await h.engine.run(mode: .drain) { progress.append($0.done) } == .idle)
        #expect(try await h.engine.snapshot().done == 3)
        #expect(progress.values.last == 3)
    }

    @Test("不支持的格式跳过，已删除的照片移出队列，导出失败退避")
    func exportProblems() async throws {
        let h = Harness()
        await h.seed(["raw": 3, "gone": 2, "flaky": 1])
        await h.library.failExport("raw", with: PhotoLibraryError.unsupportedType("com.adobe.raw-image"))
        await h.library.failExport("gone", with: PhotoLibraryError.assetMissing)
        await h.library.failExport("flaky", with: URLError(.timedOut))
        try await h.engine.setEnabled(true)
        #expect(await h.engine.run(mode: .untilIdle) == .idle)
        #expect(await h.status("raw") == .skipped)
        #expect(await h.store.item(forKey: "k-raw")?.lastError?.contains("com.adobe.raw-image") == true)
        #expect(await h.status("gone") == nil)
        #expect(await h.status("flaky") == .pending)
        #expect(await h.store.item(forKey: "k-flaky")?.attempts == 1)
    }

    @Test("增量扫描：新增的入队，删掉的移出；令牌过期时全量扫描")
    func incrementalScan() async throws {
        let h = Harness()
        await h.seed(["a": 1, "b": 2])
        h.network.set(false)
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.library.fullScans == 1)

        await h.library.setChanges(
            PhotoChanges(
                inserted: [DiscoveredAsset(localIdentifier: "c", createdAt: baseTime.addingTimeInterval(5))],
                deleted: ["a"],
                token: Data("t2".utf8)
            )
        )
        #expect(try await h.engine.scan() == 1)
        #expect(await h.library.fullScans == 1)
        #expect(await h.status("a") == nil)
        #expect(await h.status("c") == .pending)
        #expect(await h.store.meta(.changeToken) == Data("t2".utf8).base64EncodedString())

        await h.library.setTokenExpired(true)
        await h.seed(["b": 2, "c": 5, "d": 6])
        #expect(try await h.engine.scan() == 1)
        #expect(await h.library.fullScans == 2)
        #expect(await h.status("d") == .pending)
    }

    @Test("关闭同步：取消上传、删缓存，照片回到待导出")
    func disable() async throws {
        let h = Harness()
        await h.seed(["a": 1])
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.status("a") == .uploading)

        try await h.engine.setEnabled(false)
        #expect(await h.uploader.cancelCount == 1)
        #expect(await h.status("a") == .pending)
        #expect(!h.cache.contains("k-a.heic"))

        // 取消的回调晚到时不影响状态。
        await h.engine.handleUploadResult(key: "k-a", outcome: .cancelled)
        #expect(await h.status("a") == .pending)
    }

    @Test("调试开关只同步最新的几张")
    func recentOnly() async throws {
        let limits = SyncLimits(maxCachedFiles: 50, maxCachedBytes: 1 << 30, lookupBatchSize: 500, recentOnlyCount: 2)
        let h = Harness(limits: limits)
        await h.seed(["a": 1, "b": 2, "c": 3, "d": 4])
        try await h.engine.setRecentOnly(true)
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        #expect(Set(await h.uploader.jobs.map(\.key)) == ["k-c", "k-d"])
        #expect(await h.status("a") == .pending)
    }

    @Test("启动时系统里已没有的上传会重新交上去")
    func reconcileOnLaunch() async throws {
        let first = Harness()
        await first.seed(["a": 1])
        try await first.engine.setEnabled(true)
        _ = await first.engine.run(mode: .untilIdle)
        let saved = try #require(await first.store.item(forKey: "k-a"))
        #expect(saved.status == .uploading)

        // 模拟 App 重启：同一个队列，新的引擎，系统里已经没有这个上传任务。
        let second = Harness()
        _ = await second.store.insert([saved])
        await second.store.setMeta(.enabled, "1")
        await second.store.setMeta(.syncStartedAt, String(baseTime.timeIntervalSince1970))
        await second.store.setMeta(.changeToken, Data("x".utf8).base64EncodedString())
        second.cache.add("k-a.heic")
        second.cache.add("stray.heic")
        _ = await second.engine.run(mode: .untilIdle)
        #expect(await second.uploader.jobs.map(\.key) == ["k-a"])
        #expect(!second.cache.contains("stray.heic"))
    }

    @Test("登录后换了服务器：清空队列，重新扫描、重新上传")
    func serverChange() async throws {
        let h = Harness()
        await h.engine.sessionIsActive(testCredential)
        await h.seed(["a": 1])
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.status("a") == .uploading)

        await h.engine.sessionIsActive(testCredential)
        #expect(await h.status("a") == .uploading, "同一个服务器重复确认不清空")

        let other = Credential(
            server: URL(string: "https://other.example.com")!, token: "tok-2", deviceId: "2", deviceName: "x")
        await h.tokens.save(other)
        await h.engine.sessionIsActive(other)
        #expect(await h.status("a") == nil)
        #expect(await h.store.meta(.changeToken) == nil)
        #expect(await h.store.meta(.server) == "https://other.example.com")
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.status("a") == .uploading)
    }

    @Test("旧版没记服务器：退出时记下，下次登录别的服务器时清空队列")
    func legacyServerRemembered() async throws {
        let h = Harness()
        await h.seed(["a": 1])
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        #expect(await h.store.meta(.server) == nil)

        await h.tokens.clear()
        await h.engine.sessionDidEnd(testCredential)
        #expect(await h.store.meta(.server) == testServer.absoluteString)

        let other = Credential(
            server: URL(string: "https://other.example.com")!, token: "tok-2", deviceId: "2", deviceName: "x")
        await h.tokens.save(other)
        await h.engine.sessionIsActive(other)
        #expect(await h.status("a") == nil)
    }

    @Test("退出登录：取消上传，进度保留")
    func signOut() async throws {
        let h = Harness()
        await h.seed(["a": 1])
        try await h.engine.setEnabled(true)
        _ = await h.engine.run(mode: .untilIdle)
        await h.tokens.clear()
        await h.engine.sessionDidEnd(testCredential)
        #expect(await h.uploader.cancelCount == 1)
        #expect(try await h.engine.credential() == nil)
        #expect(await h.status("a") == .exported)
        #expect(try await h.engine.snapshot().phase == .notSignedIn)
        #expect(try await h.engine.settings().enabled, "开关保留，重新登录后继续同步")
    }

    @Test("没有相册权限时不扫描")
    func noAccess() async throws {
        let h = Harness()
        await h.seed(["a": 1])
        await h.library.setAccess(.denied)
        try await h.engine.setEnabled(true)
        #expect(await h.engine.run(mode: .untilIdle) == .blocked(.noPhotoAccess))
        #expect(await h.library.fullScans == 0)
    }
}

/// 收集进度回调（回调可能在任意线程）。
final class ProgressLog: Sendable {
    private let storage = Mutex<[Int]>([])

    func append(_ value: Int) { storage.withLock { $0.append(value) } }
    var values: [Int] { storage.withLock { $0 } }
}
