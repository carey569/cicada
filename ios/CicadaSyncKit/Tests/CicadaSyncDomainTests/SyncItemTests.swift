import Foundation
import Testing

@testable import CicadaSyncDomain

private let start = Date(timeIntervalSince1970: 1_800_000_000)
private let original = ExportedOriginal(
    cacheFileName: "k.heic",
    fileName: "IMG_0001.HEIC",
    mimeType: "image/heic",
    byteCount: 2_000_000
)

private func newItem(createdAt: Date? = start) -> SyncItem {
    .discovered(key: "k", localIdentifier: "A/L0/001", createdAt: createdAt, syncStartedAt: start, now: start)
}

@Suite("同步项的状态流转")
struct SyncItemTests {
    @Test("早于开启时间或没有创建时间的算历史照片")
    func backfillFlag() {
        #expect(newItem(createdAt: start.addingTimeInterval(-1)).isBackfill)
        #expect(newItem(createdAt: nil).isBackfill)
        #expect(!newItem(createdAt: start).isBackfill)
        #expect(!newItem(createdAt: start.addingTimeInterval(60)).isBackfill)
    }

    @Test("正常流程：查询 → 导出 → 上传 → 完成")
    func happyPath() throws {
        var item = newItem()
        try item.markLookedUp(known: false, now: start)
        #expect(item.status == .pending)
        #expect(item.lookedUp)
        try item.markExported(original, now: start)
        try item.markUploading(now: start)
        try item.markDone(serverStatus: .created, recordId: "42", now: start)
        #expect(item.status == .done)
        #expect(item.recordId == "42")
        #expect(item.export == nil)
    }

    @Test("服务器已有的照片查询后直接完成")
    func knownByServer() throws {
        var item = newItem()
        try item.markLookedUp(known: true, now: start)
        #expect(item.status == .done)
        #expect(item.serverStatus == .exists)
    }

    @Test("上传失败退避，次数用完进入 failed")
    func retryUntilFailed() throws {
        let policy = RetryPolicy(maxAttempts: 3, baseDelay: 10, maxDelay: 100)
        var item = newItem()
        try item.markExported(original, now: start)
        try item.markUploading(now: start)
        try item.recordFailure(reason: "500", now: start, policy: policy)
        #expect(item.status == .exported)
        #expect(item.nextAttemptAt == start.addingTimeInterval(10))
        #expect(!item.isDue(at: start.addingTimeInterval(5)))
        #expect(item.isDue(at: start.addingTimeInterval(10)))
        try item.markUploading(now: start)
        try item.recordFailure(reason: "500", now: start, policy: policy)
        #expect(item.nextAttemptAt == start.addingTimeInterval(20))
        try item.markUploading(now: start)
        try item.recordFailure(reason: "最后一次", now: start, policy: policy)
        #expect(item.status == .failed)
        #expect(item.export == nil)
        #expect(item.lastError == "最后一次")
    }

    @Test("导出失败回到 pending")
    func exportFailureStaysPending() throws {
        var item = newItem()
        try item.recordFailure(reason: "iCloud 下载失败", now: start, policy: .standard)
        #expect(item.status == .pending)
        #expect(item.attempts == 1)
    }

    @Test("手动重试清零次数")
    func manualRetry() throws {
        let policy = RetryPolicy(maxAttempts: 1, baseDelay: 1, maxDelay: 1)
        var item = newItem()
        try item.recordFailure(reason: "x", now: start, policy: policy)
        #expect(item.status == .failed)
        try item.retry(now: start)
        #expect(item.status == .pending)
        #expect(item.attempts == 0)
        #expect(item.lastError == nil)
    }

    @Test("非法流转抛错")
    func invalidTransitions() throws {
        var item = newItem()
        #expect(throws: InvalidTransitionError.self) { try item.markUploading(now: start) }
        #expect(throws: InvalidTransitionError.self) { try item.revertUpload(now: start) }
        #expect(throws: InvalidTransitionError.self) { try item.retry(now: start) }
        try item.markDone(serverStatus: .exists, recordId: nil, now: start)
        #expect(throws: InvalidTransitionError.self) { try item.markSkipped(reason: "x", now: start) }
        #expect(throws: InvalidTransitionError.self) {
            try item.markDone(serverStatus: .created, recordId: nil, now: start)
        }
    }

    @Test("撤回上传和丢弃导出")
    func revertAndDiscard() throws {
        var item = newItem()
        try item.markExported(original, now: start)
        try item.markUploading(now: start)
        try item.revertUpload(now: start)
        #expect(item.status == .exported)
        #expect(item.attempts == 0)
        try item.discardExport(now: start)
        #expect(item.status == .pending)
        #expect(item.export == nil)
    }
}

@Suite("同步条件和限制")
struct SyncPolicyTests {
    @Test("退避时间翻倍并封顶")
    func backoff() {
        let policy = RetryPolicy(maxAttempts: 10, baseDelay: 30, maxDelay: 100)
        #expect(policy.delay(afterAttempt: 1) == 30)
        #expect(policy.delay(afterAttempt: 2) == 60)
        #expect(policy.delay(afterAttempt: 3) == 100)
    }

    @Test("缓存按个数和字节数限制")
    func cacheRoom() {
        let limits = SyncLimits(maxCachedFiles: 2, maxCachedBytes: 100, lookupBatchSize: 500, recentOnlyCount: 20)
        #expect(CacheUsage(files: 1, bytes: 99).hasRoom(within: limits))
        #expect(!CacheUsage(files: 2, bytes: 0).hasRoom(within: limits))
        #expect(!CacheUsage(files: 0, bytes: 100).hasRoom(within: limits))
    }

    @Test("条件按优先级给出第一个阻碍")
    func blockers() {
        func conditions(
            enabled: Bool = true,
            signedIn: Bool = true,
            needsReauth: Bool = false,
            access: PhotoAccess = .full,
            wifi: Bool = true
        ) -> SyncConditions {
            SyncConditions(
                enabled: enabled,
                signedIn: signedIn,
                needsReauth: needsReauth,
                photoAccess: access,
                onUnmeteredWiFi: wifi
            )
        }
        #expect(conditions().blocker == nil)
        #expect(conditions(access: .limited).blocker == nil)
        #expect(conditions(signedIn: false, wifi: false).blocker == .notSignedIn)
        #expect(conditions(needsReauth: true).blocker == .needsReauth)
        #expect(conditions(access: .denied).blocker == .noPhotoAccess)
        #expect(conditions(enabled: false).blocker == .disabled)
        #expect(conditions(wifi: false).blocker == .waitingForWiFi)
    }

    @Test("只接收约定的 6 种图片类型")
    func uploadableTypes() {
        for mime in ["image/heic", "image/heif", "image/jpeg", "image/png", "image/gif", "image/webp", "IMAGE/HEIC"] {
            #expect(UploadableImageType.accepts(mimeType: mime))
        }
        #expect(!UploadableImageType.accepts(mimeType: "image/x-adobe-dng"))
        #expect(!UploadableImageType.accepts(mimeType: "video/quicktime"))
    }
}
