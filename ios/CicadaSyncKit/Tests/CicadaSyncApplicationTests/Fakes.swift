import CicadaSyncApplication
import CicadaSyncDomain
import Foundation
import Synchronization

let baseTime = Date(timeIntervalSince1970: 1_800_000_000)
// 字面量地址一定合法，兜底值只是为了不用强制解包。
let testServer = URL(string: "https://cicada.example.com") ?? URL(filePath: "/")
let testCredential = Credential(server: testServer, token: "t0k", deviceId: "1", deviceName: "测试 iPhone")

/// 内存里的同步队列。
actor InMemoryStore: SyncStore {
    var rows: [String: SyncItem] = [:]
    var metaValues: [MetaKey: String] = [:]

    func insert(_ items: [SyncItem]) -> Int {
        var count = 0
        for item in items where rows[item.key] == nil {
            rows[item.key] = item
            count += 1
        }
        return count
    }

    func item(forKey key: String) -> SyncItem? { rows[key] }

    func save(_ item: SyncItem) {
        guard rows[item.key] != nil else { return }
        rows[item.key] = item
    }

    func saveAll(_ items: [SyncItem]) {
        for item in items { save(item) }
    }

    func delete(keys: [String]) {
        for key in keys { rows[key] = nil }
    }

    func deleteAll() { rows = [:] }

    func items(withStatuses statuses: Set<SyncStatus>) -> [SyncItem] {
        sorted(rows.values.filter { statuses.contains($0.status) })
    }

    func itemsNeedingLookup(limit: Int) -> [SyncItem] {
        Array(sorted(rows.values.filter { $0.status == .pending && !$0.lookedUp }).prefix(limit))
    }

    func exportCandidates(now: Date, limit: Int, recentOnly: Int?) -> [SyncItem] {
        var pool = sorted(Array(rows.values))
        if let recentOnly { pool = Array(pool.prefix(recentOnly)) }
        return Array(pool.filter { $0.status == .pending && $0.lookedUp && $0.isDue(at: now) }.prefix(limit))
    }

    func uploadCandidates(now: Date, limit: Int) -> [SyncItem] {
        Array(sorted(rows.values.filter { $0.status == .exported && $0.isDue(at: now) }).prefix(limit))
    }

    func cacheUsage() -> CacheUsage {
        let cached = rows.values.filter { ($0.status == .exported || $0.status == .uploading) && $0.export != nil }
        return CacheUsage(files: cached.count, bytes: cached.reduce(0) { $0 + ($1.export?.byteCount ?? 0) })
    }

    func counts() -> [SyncStatus: Int] {
        Dictionary(grouping: rows.values, by: \.status).mapValues(\.count)
    }

    func problems(limit: Int) -> [SyncItem] {
        Array(rows.values.filter { $0.status == .failed || $0.status == .skipped }.prefix(limit))
    }

    func meta(_ key: MetaKey) -> String? { metaValues[key] }

    func setMeta(_ key: MetaKey, _ value: String?) { metaValues[key] = value }

    private func sorted(_ items: some Sequence<SyncItem>) -> [SyncItem] {
        items.sorted { ($0.createdAt ?? .distantPast) > ($1.createdAt ?? .distantPast) }
    }
}

/// 假相册：照片、权限、变更和导出结果都可以在测试里设置。
actor FakeLibrary: PhotoLibrary {
    var accessValue: PhotoAccess = .full
    var assets: [DiscoveredAsset] = []
    var pendingChanges: PhotoChanges?
    var tokenExpired = false
    var exportFailures: [String: any Error] = [:]
    var exportCount = 0
    var fullScans = 0

    func setAssets(_ assets: [DiscoveredAsset]) { self.assets = assets }
    func setChanges(_ changes: PhotoChanges?) { pendingChanges = changes }
    func setTokenExpired(_ expired: Bool) { tokenExpired = expired }
    func setAccess(_ access: PhotoAccess) { accessValue = access }
    func failExport(_ localIdentifier: String, with error: any Error) { exportFailures[localIdentifier] = error }

    func access() -> PhotoAccess { accessValue }

    func currentChangeToken() -> Data { Data("token-\(assets.count)".utf8) }

    func allImages() -> [DiscoveredAsset] {
        fullScans += 1
        return assets.sorted { ($0.createdAt ?? .distantPast) > ($1.createdAt ?? .distantPast) }
    }

    func changes(since token: Data) throws -> PhotoChanges {
        if tokenExpired { throw PhotoLibraryError.changeTokenExpired }
        defer { pendingChanges = nil }
        return pendingChanges ?? PhotoChanges(inserted: [], deleted: [], token: token)
    }

    func exportOriginal(localIdentifier: String, into directory: URL, baseName: String) throws -> ExportedOriginal {
        if let error = exportFailures[localIdentifier] { throw error }
        exportCount += 1
        return ExportedOriginal(
            cacheFileName: "\(baseName).heic",
            fileName: "\(localIdentifier).HEIC",
            mimeType: "image/heic",
            byteCount: 1000
        )
    }
}

/// 假上传：记下交来的任务；可以让它在交上来后自动回报结果。
actor FakeUploader: Uploader {
    var jobs: [UploadJob] = []
    var active: Set<String> = []
    var cancelCount = 0
    var autoComplete: (@Sendable (String) async -> Void)?

    func setAutoComplete(_ handler: (@Sendable (String) async -> Void)?) { autoComplete = handler }
    func setActive(_ keys: Set<String>) { active = keys }

    func enqueue(_ job: UploadJob, credential: Credential) {
        jobs.append(job)
        active.insert(job.key)
        if let autoComplete {
            let key = job.key
            Task {
                try? await Task.sleep(for: .milliseconds(20))
                self.finish(key)
                await autoComplete(key)
            }
        }
    }

    func finish(_ key: String) { active.remove(key) }

    func activeKeys() -> Set<String> { active }

    func cancelAll() {
        cancelCount += 1
        active = []
    }
}

final class FakeNetwork: NetworkStatus {
    private let wifi = Mutex(true)

    func set(_ onWiFi: Bool) { wifi.withLock { $0 = onWiFi } }

    func isOnUnmeteredWiFi() -> Bool { wifi.withLock { $0 } }
}

actor FakeAPI: CicadaAPI {
    var known: Set<String> = []
    var lookups: [[String]] = []
    var lookupError: (any Error)?
    var registeredServers: [URL] = []

    func setKnown(_ keys: Set<String>) { known = keys }
    func setLookupError(_ error: (any Error)?) { lookupError = error }

    func registerDevice(server: URL, password: String, name: String) throws -> Credential {
        guard password == "secret" else { throw CicadaAPIError.loginFailed }
        registeredServers.append(server)
        return Credential(server: server, token: "tok-\(registeredServers.count)", deviceId: "1", deviceName: name)
    }

    func lookup(keys: [String], credential: Credential) throws -> Set<String> {
        if let lookupError { throw lookupError }
        lookups.append(keys)
        return known.intersection(keys)
    }
}

actor FakeTokens: TokenStore {
    var credential: Credential?

    init(_ credential: Credential? = nil) { self.credential = credential }

    func load() -> Credential? { credential }
    func save(_ credential: Credential) { self.credential = credential }
    func clear() { credential = nil }
}

/// key 就是 "k-" 加标识符，方便断言。
struct PlainKeying: AssetKeying {
    func key(for localIdentifier: String) -> String { "k-\(localIdentifier)" }
}

final class FakeCache: CacheDirectory {
    let url = URL(fileURLWithPath: "/tmp/cicada-test-cache", isDirectory: true)
    private let names = Mutex<Set<String>>([])

    func add(_ name: String) { names.withLock { _ = $0.insert(name) } }
    func contains(_ name: String) -> Bool { names.withLock { $0.contains(name) } }
    func fileURL(named name: String) -> URL { url.appending(path: name) }
    func remove(named name: String) { names.withLock { _ = $0.remove(name) } }
    func exists(named name: String) -> Bool { contains(name) }
    func fileNames() -> [String] { names.withLock { Array($0) } }
}

/// 导出时同步写入假缓存（真实适配器会在缓存目录里写文件）。
actor CachingLibrary: PhotoLibrary {
    let inner: FakeLibrary
    let cache: FakeCache

    init(inner: FakeLibrary, cache: FakeCache) {
        self.inner = inner
        self.cache = cache
    }

    func access() async -> PhotoAccess { await inner.access() }
    func currentChangeToken() async throws -> Data { await inner.currentChangeToken() }
    func allImages() async throws -> [DiscoveredAsset] { await inner.allImages() }
    func changes(since token: Data) async throws -> PhotoChanges { try await inner.changes(since: token) }

    func exportOriginal(localIdentifier: String, into directory: URL, baseName: String) async throws
        -> ExportedOriginal
    {
        let original = try await inner.exportOriginal(
            localIdentifier: localIdentifier,
            into: directory,
            baseName: baseName
        )
        cache.add(original.cacheFileName)
        return original
    }
}

final class FakeClock: SyncClock {
    private let current = Mutex(baseTime)

    func now() -> Date { current.withLock { $0 } }
    func advance(_ seconds: TimeInterval) { current.withLock { $0 = $0.addingTimeInterval(seconds) } }
}

/// 一套装好假实现的引擎。
struct Harness {
    let store = InMemoryStore()
    let library = FakeLibrary()
    let uploader = FakeUploader()
    let network = FakeNetwork()
    let api = FakeAPI()
    let tokens: FakeTokens
    let cache = FakeCache()
    let clock = FakeClock()
    let engine: SyncEngine

    init(
        signedIn: Bool = true,
        limits: SyncLimits = .standard,
        retryPolicy: RetryPolicy = RetryPolicy(maxAttempts: 3, baseDelay: 10, maxDelay: 60)
    ) {
        tokens = FakeTokens(signedIn ? testCredential : nil)
        engine = SyncEngine(
            store: store,
            library: CachingLibrary(inner: library, cache: cache),
            uploader: uploader,
            network: network,
            api: api,
            tokens: tokens,
            keying: PlainKeying(),
            cache: cache,
            clock: clock,
            limits: limits,
            retryPolicy: retryPolicy,
            drainPollInterval: .milliseconds(10)
        )
    }

    /// 打开同步时的时间是 baseTime；`offsets` 是各张照片相对它的秒数（负数是历史照片）。
    func seed(_ offsets: [String: TimeInterval]) async {
        await library.setAssets(
            offsets.map { DiscoveredAsset(localIdentifier: $0.key, createdAt: baseTime.addingTimeInterval($0.value)) }
        )
    }

    func status(_ id: String) async -> SyncStatus? {
        await store.item(forKey: "k-\(id)")?.status
    }
}
