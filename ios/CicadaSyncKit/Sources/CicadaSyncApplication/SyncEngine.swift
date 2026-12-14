import CicadaSyncDomain
import Foundation
import os

/// 同步设置（存在同步队列的 meta 表里）。
public struct SyncSettings: Sendable, Equatable {
    /// 「自动同步」开关。
    public let enabled: Bool
    /// 调试开关「只同步最近 20 张」。
    public let recentOnly: Bool
    /// 第一次打开自动同步的时间；早于它的照片算历史照片。
    public let syncStartedAt: Date?
    /// 服务器说令牌无效，等用户重新登录。
    public let needsReauth: Bool
    /// 最近一次有照片传完的时间。
    public let lastSuccessAt: Date?
}

/// 用例层自己的错误。
public enum SyncEngineError: Error, Equatable {
    /// 服务器地址不对：必须是 https（本机调试可以用 http://localhost）。
    case invalidServer
}

/// 相册同步的全部用例：登录、开关、扫描、导出、交给上传、处理上传结果。
///
/// 是一个 actor：前台、后台刷新、后台处理任务、上传回调都可能同时调用它。
/// 同一时间只跑一次导出循环（``run(mode:progress:)``），重复调用只扫描不导出。
public actor SyncEngine {
    /// 进度回调（后台补传任务用来更新系统显示的进度）。
    public typealias ProgressHandler = @Sendable (SyncSnapshot) -> Void

    private static let exportBatchSize = 5

    private let store: any SyncStore
    private let library: any PhotoLibrary
    private let uploader: any Uploader
    private let network: any NetworkStatus
    private let api: any CicadaAPI
    private let tokens: any TokenStore
    private let keying: any AssetKeying
    private let cache: any CacheDirectory
    private let clock: any SyncClock
    private let limits: SyncLimits
    private let retryPolicy: RetryPolicy
    private let drainPollInterval: Duration
    private let logger = Logger(subsystem: "ai.cicada.sync", category: "engine")

    private var isScanning = false
    private var isRunning = false
    private var hasReconciled = false

    /// 创建。
    ///
    /// - Parameter drainPollInterval: ``SyncMode/drain`` 模式下等上传结果时多久看一次。
    public init(
        store: any SyncStore,
        library: any PhotoLibrary,
        uploader: any Uploader,
        network: any NetworkStatus,
        api: any CicadaAPI,
        tokens: any TokenStore,
        keying: any AssetKeying,
        cache: any CacheDirectory,
        clock: any SyncClock,
        limits: SyncLimits = .standard,
        retryPolicy: RetryPolicy = .standard,
        drainPollInterval: Duration = .seconds(2)
    ) {
        self.store = store
        self.library = library
        self.uploader = uploader
        self.network = network
        self.api = api
        self.tokens = tokens
        self.keying = keying
        self.cache = cache
        self.clock = clock
        self.limits = limits
        self.retryPolicy = retryPolicy
        self.drainPollInterval = drainPollInterval
    }

    // MARK: - 设置

    /// 当前设置。
    public func settings() async throws -> SyncSettings {
        SyncSettings(
            enabled: try await store.meta(.enabled) == "1",
            recentOnly: try await store.meta(.recentOnly) == "1",
            syncStartedAt: Self.decodeDate(try await store.meta(.syncStartedAt)),
            needsReauth: try await store.meta(.needsReauth) == "1",
            lastSuccessAt: Self.decodeDate(try await store.meta(.lastSuccessAt))
        )
    }

    /// 打开或关闭自动同步。
    ///
    /// 第一次打开时记下时间，早于它的照片算历史照片。关闭时取消所有上传，删掉缓存里的原图。
    public func setEnabled(_ enabled: Bool) async throws {
        if enabled {
            if try await store.meta(.syncStartedAt) == nil {
                try await store.setMeta(.syncStartedAt, Self.encodeDate(clock.now()))
            }
            try await store.setMeta(.enabled, "1")
            logger.info("打开自动同步")
            return
        }
        try await store.setMeta(.enabled, "0")
        await uploader.cancelAll()
        try await discardExports()
        logger.info("关闭自动同步，已取消排队中的上传")
    }

    /// 打开或关闭调试开关「只同步最近 20 张」。
    public func setRecentOnly(_ recentOnly: Bool) async throws {
        try await store.setMeta(.recentOnly, recentOnly ? "1" : "0")
    }

    // MARK: - 登录

    /// 当前登录的设备。
    public func credential() async throws -> Credential? {
        try await tokens.load()
    }

    /// 用登录密码换设备令牌。换了服务器时清空本地队列，重新扫描、重新问服务器。
    ///
    /// - Throws: ``SyncEngineError/invalidServer``、``CicadaAPIError``。
    @discardableResult
    public func signIn(server: URL, password: String, deviceName: String) async throws -> Credential {
        let server = try Self.normalizedServer(server)
        let previous = try await tokens.load()
        let credential = try await api.registerDevice(server: server, password: password, name: deviceName)
        if let previous, previous.server != credential.server {
            await uploader.cancelAll()
            try await resetQueue()
            logger.notice("换了服务器，已清空本地同步队列")
        }
        try await tokens.save(credential)
        try await store.setMeta(.needsReauth, nil)
        logger.info("设备已登录")
        return credential
    }

    /// 退出登录：删掉令牌，取消所有上传；同步进度保留。
    public func signOut() async throws {
        await uploader.cancelAll()
        try await tokens.clear()
        try await store.setMeta(.needsReauth, nil)
        for var item in try await store.items(withStatuses: [.uploading]) {
            try item.revertUpload(now: clock.now())
            try await store.save(item)
        }
        logger.info("设备已退出登录")
    }

    /// 检查令牌是否还有效（用空的 lookup）。无效时标记为需要重新登录。
    ///
    /// - Returns: 令牌有效返回 true；没登录、无效或网络不通返回 false。
    @discardableResult
    public func verifyCredential() async -> Bool {
        do {
            guard let credential = try await tokens.load() else { return false }
            _ = try await api.lookup(keys: [], credential: credential)
            try await store.setMeta(.needsReauth, nil)
            return true
        } catch CicadaAPIError.unauthorized {
            try? await store.setMeta(.needsReauth, "1")
            logger.notice("设备令牌无效，需要重新登录")
            return false
        } catch {
            logger.error("检查设备令牌失败：\(String(describing: error), privacy: .public)")
            return false
        }
    }

    // MARK: - 同步

    /// 扫描一次相册，再导出、交给系统上传。
    ///
    /// - Parameters:
    ///   - mode: ``SyncMode/untilIdle`` 交给系统上传后就返回；``SyncMode/drain`` 一直等到全部传完。
    ///   - progress: 每处理一批照片回调一次。
    public func run(mode: SyncMode, progress: ProgressHandler? = nil) async -> SyncRunResult {
        do {
            try await scan()
        } catch is CancellationError {
            return .cancelled
        } catch {
            logger.error("扫描相册失败：\(String(describing: error), privacy: .public)")
        }
        guard !isRunning else { return .alreadyRunning }
        isRunning = true
        defer { isRunning = false }
        do {
            try await reconcileIfNeeded()
            return try await pump(mode: mode, progress: progress)
        } catch is CancellationError {
            return .cancelled
        } catch CicadaAPIError.unauthorized {
            try? await store.setMeta(.needsReauth, "1")
            logger.notice("设备令牌无效，暂停同步")
            return .blocked(.needsReauth)
        } catch {
            logger.error("同步出错：\(String(describing: error), privacy: .public)")
            return .failed(String(describing: error))
        }
    }

    /// 扫描相册：有变更令牌时增量扫描，令牌过期或没有令牌时全量扫描。
    ///
    /// - Returns: 新加入队列的照片数。
    @discardableResult
    public func scan() async throws -> Int {
        guard !isScanning else { return 0 }
        isScanning = true
        defer { isScanning = false }
        let settings = try await settings()
        guard settings.enabled, let startedAt = settings.syncStartedAt else { return 0 }
        guard await library.access().canRead else { return 0 }
        if let encoded = try await store.meta(.changeToken), let token = Data(base64Encoded: encoded) {
            do {
                let changes = try await library.changes(since: token)
                return try await apply(changes, syncStartedAt: startedAt)
            } catch PhotoLibraryError.changeTokenExpired {
                logger.notice("相册变更令牌过期，改为全量扫描")
            }
        }
        return try await fullScan(syncStartedAt: startedAt)
    }

    /// 系统后台上传的结果。
    public func handleUploadResult(key: String, outcome: UploadOutcome) async {
        do {
            guard var item = try await store.item(forKey: key) else { return }
            let now = clock.now()
            let cacheFile = item.export?.cacheFileName
            let inFlight = item.status == .uploading || item.status == .exported
            switch outcome {
            case .uploaded(let status, let recordId):
                guard item.status.isOutstanding else { return }
                try item.markDone(serverStatus: status, recordId: recordId, now: now)
                try await store.setMeta(.lastSuccessAt, Self.encodeDate(now))
            case .rejected(let code, let message):
                guard inFlight else { return }
                try item.markSkipped(reason: "服务器拒收：\(message)（\(code)）", now: now)
            case .unauthorized:
                try await store.setMeta(.needsReauth, "1")
                if item.status == .uploading { try item.revertUpload(now: now) }
                await uploader.cancelAll()
                logger.notice("上传时设备令牌无效，暂停同步")
            case .retryable(let reason):
                guard inFlight else { return }
                try item.recordFailure(reason: reason, now: now, policy: retryPolicy)
            case .cancelled:
                guard item.status == .uploading else { return }
                try item.revertUpload(now: now)
            }
            try await store.save(item)
            if let cacheFile, item.export == nil {
                cache.remove(named: cacheFile)
            }
        } catch {
            logger.error("处理上传结果失败：\(String(describing: error), privacy: .public)")
        }
    }

    /// 把重试次数用完的照片放回队列。
    ///
    /// - Returns: 放回了几张。
    @discardableResult
    public func retryFailed() async throws -> Int {
        let failed = try await store.items(withStatuses: [.failed])
        let now = clock.now()
        var items: [SyncItem] = []
        for var item in failed {
            try item.retry(now: now)
            items.append(item)
        }
        try await store.saveAll(items)
        return items.count
    }

    /// 失败和跳过的照片（给用户看原因）。
    public func problems(limit: Int = 200) async throws -> [SyncItem] {
        try await store.problems(limit: limit)
    }

    /// 当前状态。
    public func snapshot() async throws -> SyncSnapshot {
        let settings = try await settings()
        let counts = try await store.counts()
        let credential = try await tokens.load()
        let access = await library.access()
        let onWiFi = await network.isOnUnmeteredWiFi()
        let total = counts.values.reduce(0, +)
        let remaining = SyncStatus.allCases.filter(\.isOutstanding).reduce(0) { $0 + (counts[$1] ?? 0) }
        let uploading = counts[.uploading] ?? 0
        let phase: SyncPhase
        if credential == nil {
            phase = .notSignedIn
        } else if settings.needsReauth {
            phase = .needsReauth
        } else if !access.canRead {
            phase = .noPhotoAccess
        } else if !settings.enabled {
            phase = .paused
        } else if isRunning || isScanning {
            phase = .syncing
        } else if remaining > 0 && !onWiFi {
            phase = .waitingForWiFi
        } else if uploading > 0 {
            phase = .uploading
        } else if remaining > 0 {
            phase = .queued
        } else {
            phase = .upToDate
        }
        return SyncSnapshot(
            phase: phase,
            total: total,
            done: counts[.done] ?? 0,
            remaining: remaining,
            uploading: uploading,
            failed: counts[.failed] ?? 0,
            skipped: counts[.skipped] ?? 0,
            lastSuccessAt: settings.lastSuccessAt,
            enabled: settings.enabled,
            recentOnly: settings.recentOnly,
            credential: credential
        )
    }

    // MARK: - 扫描

    private func fullScan(syncStartedAt: Date) async throws -> Int {
        let token = try await library.currentChangeToken()
        let assets = try await library.allImages()
        let now = clock.now()
        var seen = Set<String>()
        var discovered: [SyncItem] = []
        discovered.reserveCapacity(assets.count)
        for asset in assets {
            let key = keying.key(for: asset.localIdentifier)
            seen.insert(key)
            discovered.append(
                .discovered(
                    key: key,
                    localIdentifier: asset.localIdentifier,
                    createdAt: asset.createdAt,
                    syncStartedAt: syncStartedAt,
                    now: now
                )
            )
        }
        let inserted = try await store.insert(discovered)
        let vanished = try await store.items(withStatuses: [.pending, .exported]).filter { !seen.contains($0.key) }
        try await remove(vanished)
        try await store.setMeta(.changeToken, token.base64EncodedString())
        logger.info("全量扫描：共 \(assets.count) 张，新增 \(inserted) 张，移除 \(vanished.count) 张")
        return inserted
    }

    private func apply(_ changes: PhotoChanges, syncStartedAt: Date) async throws -> Int {
        let now = clock.now()
        let discovered = changes.inserted.map {
            SyncItem.discovered(
                key: keying.key(for: $0.localIdentifier),
                localIdentifier: $0.localIdentifier,
                createdAt: $0.createdAt,
                syncStartedAt: syncStartedAt,
                now: now
            )
        }
        let inserted = try await store.insert(discovered)
        if !changes.deleted.isEmpty {
            let deletedKeys = Set(changes.deleted.map { keying.key(for: $0) })
            let vanished = try await store.items(withStatuses: [.pending, .exported]).filter {
                deletedKeys.contains($0.key)
            }
            try await remove(vanished)
        }
        try await store.setMeta(.changeToken, changes.token.base64EncodedString())
        if inserted > 0 || !changes.deleted.isEmpty {
            logger.info("增量扫描：新增 \(inserted) 张，删除 \(changes.deleted.count) 张")
        }
        return inserted
    }

    private func remove(_ items: [SyncItem]) async throws {
        guard !items.isEmpty else { return }
        try await store.delete(keys: items.map(\.key))
        for name in items.compactMap(\.export?.cacheFileName) {
            cache.remove(named: name)
        }
    }

    // MARK: - 导出与上传

    private func pump(mode: SyncMode, progress: ProgressHandler?) async throws -> SyncRunResult {
        // 这一轮有没有联系过服务器。没有新照片要查询时也报到一次：服务器靠「最后联系时间」
        // 发现同步停了（签名过期、App 被划掉），几天不拍照不能被当成停了。
        var reported = false
        while true {
            try Task.checkCancellation()
            let credential = try await tokens.load()
            let settings = try await settings()
            let conditions = SyncConditions(
                enabled: settings.enabled,
                signedIn: credential != nil,
                needsReauth: settings.needsReauth,
                photoAccess: await library.access(),
                onUnmeteredWiFi: await network.isOnUnmeteredWiFi()
            )
            if let blocker = conditions.blocker { return .blocked(blocker) }
            guard let credential else { return .blocked(.notSignedIn) }

            if try await lookupUnknown(credential: credential) { reported = true }
            if !reported {
                _ = try await api.lookup(keys: [], credential: credential)
                reported = true
            }
            try await submitUploads(credential: credential)
            let processed = try await exportBatch(recentOnly: settings.recentOnly)
            if let progress { progress(try await snapshot()) }
            if processed > 0 { continue }

            guard mode == .drain, try await store.counts()[.uploading, default: 0] > 0 else { return .idle }
            try await Task.sleep(for: drainPollInterval)
        }
    }

    /// 问服务器哪些照片已经有了（重装 App 后避免重复上传）。
    ///
    /// - Returns: 是否发过查询请求。
    @discardableResult
    private func lookupUnknown(credential: Credential) async throws -> Bool {
        var asked = false
        while true {
            try Task.checkCancellation()
            let batch = try await store.itemsNeedingLookup(limit: limits.lookupBatchSize)
            if batch.isEmpty { return asked }
            asked = true
            let known = try await api.lookup(keys: batch.map(\.key), credential: credential)
            let now = clock.now()
            var updated: [SyncItem] = []
            for var item in batch {
                try item.markLookedUp(known: known.contains(item.key), now: now)
                updated.append(item)
            }
            try await store.saveAll(updated)
            logger.info("查询服务器：\(batch.count) 张里已有 \(known.count) 张")
        }
    }

    /// 把已导出、不在退避期的原图交给系统上传。
    private func submitUploads(credential: Credential) async throws {
        let candidates = try await store.uploadCandidates(now: clock.now(), limit: limits.maxCachedFiles)
        guard !candidates.isEmpty else { return }
        let active = await uploader.activeKeys()
        for var item in candidates {
            guard let original = item.export else { continue }
            let now = clock.now()
            guard cache.exists(named: original.cacheFileName) else {
                try item.discardExport(now: now)
                try await store.save(item)
                continue
            }
            if !active.contains(item.key) {
                let job = UploadJob(
                    key: item.key,
                    fileURL: cache.fileURL(named: original.cacheFileName),
                    mimeType: original.mimeType,
                    fileName: original.fileName,
                    takenAt: item.createdAt,
                    isBackfill: item.isBackfill
                )
                do {
                    try await uploader.enqueue(job, credential: credential)
                } catch {
                    try item.recordFailure(reason: "交给系统上传失败：\(error)", now: now, policy: retryPolicy)
                    try await store.save(item)
                    continue
                }
            }
            try item.markUploading(now: now)
            try await store.save(item)
        }
    }

    /// 导出一批原图。
    ///
    /// - Returns: 处理了几张（导出、跳过、失败都算）；0 表示没有能导出的，或者缓存满了。
    private func exportBatch(recentOnly: Bool) async throws -> Int {
        let candidates = try await store.exportCandidates(
            now: clock.now(),
            limit: Self.exportBatchSize,
            recentOnly: recentOnly ? limits.recentOnlyCount : nil
        )
        var processed = 0
        for candidate in candidates {
            try Task.checkCancellation()
            guard try await store.cacheUsage().hasRoom(within: limits) else { break }
            guard await network.isOnUnmeteredWiFi() else { break }
            try await export(candidate)
            processed += 1
        }
        return processed
    }

    private func export(_ candidate: SyncItem) async throws {
        let original: ExportedOriginal
        do {
            original = try await library.exportOriginal(
                localIdentifier: candidate.localIdentifier,
                into: cache.url,
                baseName: candidate.key
            )
        } catch is CancellationError {
            throw CancellationError()
        } catch PhotoLibraryError.assetMissing {
            try await store.delete(keys: [candidate.key])
            return
        } catch PhotoLibraryError.unsupportedType(let type) {
            try await update(candidate.key) { item, now in
                try item.markSkipped(reason: "不支持的格式：\(type)", now: now)
            }
            return
        } catch {
            try await update(candidate.key) { [retryPolicy] item, now in
                try item.recordFailure(reason: "导出原图失败：\(error)", now: now, policy: retryPolicy)
            }
            return
        }
        // 导出期间这张照片可能被扫描删掉了，重新读一次再改。
        guard var current = try await store.item(forKey: candidate.key), current.status == .pending else {
            cache.remove(named: original.cacheFileName)
            return
        }
        try current.markExported(original, now: clock.now())
        try await store.save(current)
    }

    private func update(_ key: String, _ change: (inout SyncItem, Date) throws -> Void) async throws {
        guard var item = try await store.item(forKey: key), item.status.isOutstanding else { return }
        try change(&item, clock.now())
        try await store.save(item)
    }

    // MARK: - 清理

    /// 每次启动后第一次同步前：系统里已经没有的上传改回 `exported`，删掉没人引用的缓存文件。
    private func reconcileIfNeeded() async throws {
        guard !hasReconciled else { return }
        let active = await uploader.activeKeys()
        let now = clock.now()
        var reverted: [SyncItem] = []
        for var item in try await store.items(withStatuses: [.uploading]) where !active.contains(item.key) {
            try item.revertUpload(now: now)
            reverted.append(item)
        }
        try await store.saveAll(reverted)
        let referenced = Set(
            try await store.items(withStatuses: [.exported, .uploading]).compactMap(\.export?.cacheFileName)
        )
        for name in cache.fileNames() where !referenced.contains(name) {
            cache.remove(named: name)
        }
        hasReconciled = true
        if !reverted.isEmpty {
            logger.info("系统里已没有 \(reverted.count) 个上传任务，改为重新上传")
        }
    }

    /// 关闭同步时：已导出、上传中的都改回 `pending`，删掉缓存文件。
    private func discardExports() async throws {
        let now = clock.now()
        for var item in try await store.items(withStatuses: [.exported, .uploading]) {
            let name = item.export?.cacheFileName
            try item.discardExport(now: now)
            try await store.save(item)
            if let name { cache.remove(named: name) }
        }
    }

    /// 换服务器时：清空队列和变更令牌，删掉全部缓存文件。
    private func resetQueue() async throws {
        try await store.deleteAll()
        try await store.setMeta(.changeToken, nil)
        try await store.setMeta(.lastSuccessAt, nil)
        for name in cache.fileNames() {
            cache.remove(named: name)
        }
    }

    // MARK: - 工具

    /// 规范服务器地址：只留 scheme、host（小写）、port；必须是 https，本机调试可以用 http://localhost。
    static func normalizedServer(_ url: URL) throws -> URL {
        guard var components = URLComponents(url: url, resolvingAgainstBaseURL: false),
            let scheme = components.scheme?.lowercased(),
            let host = components.host, !host.isEmpty
        else { throw SyncEngineError.invalidServer }
        let isLocal = host == "localhost" || host == "127.0.0.1"
        guard scheme == "https" || (scheme == "http" && isLocal) else { throw SyncEngineError.invalidServer }
        components.scheme = scheme
        components.host = host.lowercased()
        components.path = ""
        components.query = nil
        components.fragment = nil
        components.user = nil
        components.password = nil
        guard let normalized = components.url else { throw SyncEngineError.invalidServer }
        return normalized
    }

    static func encodeDate(_ date: Date) -> String {
        String(date.timeIntervalSince1970)
    }

    static func decodeDate(_ value: String?) -> Date? {
        value.flatMap(Double.init).map(Date.init(timeIntervalSince1970:))
    }
}
