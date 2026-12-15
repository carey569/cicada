import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import os

/// 组合根：创建全部适配器和同步引擎。整个进程只有一个实例。
@MainActor
final class AppEnvironment {
    static let shared = AppEnvironment()

    /// 默认服务器。
    static let defaultServer = "https://cicada.agentai.ac.cn"

    let engine: SyncEngine
    let photos: PhotoKitLibrary
    let background: BackgroundSync
    private let network: PathNetworkStatus
    private let uploader: BackgroundUploader
    private let logger = Logger(subsystem: "ai.cicada", category: "app")
    private var backgroundEventsCompletion: (() -> Void)?
    private var started = false

    private init() {
        let bundleIdentifier = Bundle.main.bundleIdentifier ?? "ai.cicada.sync"
        // 目录名沿用旧版「Cicada 同步」的，覆盖安装后同步进度还在
        let support = URL.applicationSupportDirectory.appending(path: "CicadaSync", directoryHint: .isDirectory)
        let store: any SyncStore
        do {
            try FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
            store = try SQLiteSyncStore(url: support.appending(path: "sync.sqlite"))
        } catch {
            // 本地数据库打不开时退回内存数据库：这次还能同步，只是进度不会保存。
            Logger(subsystem: "ai.cicada", category: "app").fault("打不开同步数据库：\(error, privacy: .public)")
            store = Self.memoryStore()
        }
        let cache: any CacheDirectory
        let cacheURL = support.appending(path: "PendingUploads", directoryHint: .isDirectory)
        if let directory = try? FileCacheDirectory(url: cacheURL) {
            cache = directory
        } else {
            cache = UnavailableCache(url: cacheURL)
        }
        photos = PhotoKitLibrary()
        network = PathNetworkStatus()
        uploader = BackgroundUploader(identifier: "\(bundleIdentifier).upload")
        engine = SyncEngine(
            store: store,
            library: photos,
            uploader: uploader,
            network: network,
            api: HTTPCicadaAPI.makeDefault(),
            tokens: KeychainTokenStore(service: "\(bundleIdentifier).device"),
            keying: SHA256AssetKeying(),
            cache: cache,
            clock: SystemClock()
        )
        background = BackgroundSync(engine: engine, bundleIdentifier: bundleIdentifier)
        let engine = engine
        uploader.delegate.setResultHandler { key, outcome in
            await engine.handleUploadResult(key: key, outcome: outcome)
        }
        uploader.delegate.setEventsFinishedHandler {
            Task { @MainActor in AppEnvironment.shared.finishBackgroundEvents() }
        }
    }

    /// 启动时调用一次：预约后台任务；网络变成 Wi-Fi 时同步一次。
    func start() {
        guard !started else { return }
        started = true
        let engine = engine
        let background = background
        Task {
            await background.scheduleAll()
        }
        let changes = network.changes
        Task {
            var wasOnWiFi = false
            for await onWiFi in changes {
                defer { wasOnWiFi = onWiFi }
                guard onWiFi, !wasOnWiFi else { continue }
                _ = await engine.run(mode: .untilIdle)
            }
        }
    }

    /// App 回到前台：检查令牌，扫描并同步。
    func foregroundSync() async {
        await engine.verifyCredential()
        let result = await engine.run(mode: .untilIdle)
        logger.info("前台同步：\(String(describing: result), privacy: .public)")
    }

    /// 系统在后台唤起 App 交上传结果时传来的完成回调。
    func setBackgroundEventsCompletion(_ completion: @escaping () -> Void) {
        backgroundEventsCompletion = completion
    }

    private func finishBackgroundEvents() {
        backgroundEventsCompletion?()
        backgroundEventsCompletion = nil
    }

    private static func memoryStore() -> any SyncStore {
        do {
            return try SQLiteSyncStore(url: nil)
        } catch {
            // 内存数据库也打不开时没有别的办法，只能停在这里。
            preconditionFailure("连内存数据库都打不开：\(error)")
        }
    }
}

/// 缓存目录建不起来时的占位：什么都不存，导出会失败并按可重试处理。
private struct UnavailableCache: CacheDirectory {
    let url: URL

    func fileURL(named name: String) -> URL { url.appending(path: name) }
    func remove(named name: String) {}
    func exists(named name: String) -> Bool { false }
    func fileNames() -> [String] { [] }
}
