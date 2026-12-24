import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import os

/// 组合根：创建全部适配器、用例和界面共用的状态。整个进程只有一个实例（``shared``）。
///
/// 功能代码这样用：
/// - 接口：``api``（`APIClient`）、``records``、``devices``、``usage``（端口，背后是 HTTP 实现）。
/// - 登录状态和用户时区：``session``（视图里也可以 `@Environment(SessionStore.self)`、`@Environment(\.timeZone)`）。
/// - 图片：``images``，视图用 `RemoteImage(path)`。
/// - 功能自己的服务：在自己的文件里 `extension AppEnvironment { static let xxx = ... }`，或放进自己的 `XxxFeature`；
///   生命周期（启动、回到前台、登录、退出、后台 URLSession 唤起）见 ``AppFeature``。
@MainActor
final class AppEnvironment {
    static let shared = AppEnvironment()

    /// 默认服务器。
    static let defaultServer = "https://cicada.agentai.ac.cn"

    // MARK: 登录和接口

    /// 登录凭据（钥匙串加内存缓存），App 的请求和相册同步共用。
    let credentials: CachedTokenStore
    /// 普通 JSON 请求的客户端（15 秒超时；401 时自动回到登录页）。
    let api: APIClient
    /// 登录状态、用户时区。
    let session: SessionStore
    /// 记录接口。
    let records: any RecordsGateway
    /// 设备接口。
    let devices: any DevicesGateway
    /// 用量统计接口。
    let usage: any UsageStatsGateway
    /// Phase 1 自进化接口（记忆、画像、反馈、准则、进化日志、回顾）。
    let evolution: any EvolutionGateway
    /// 带令牌的图片加载和缓存。
    let images: ImageLoader

    // MARK: 相册同步

    let engine: SyncEngine
    let photos: PhotoKitLibrary
    let background: BackgroundSync
    /// 把「自动同步」开关报告给服务器。
    let photoSyncReporter: PhotoSyncReporter

    /// 各功能的生命周期钩子。在 ``shared`` 创建好之后才创建，功能的 `shared` 里可以用 `AppEnvironment.shared`。
    private(set) lazy var features: [any AppFeature] = [
        CaptureFeature.shared,
        ChatFeature.shared,
        RemindersFeature.shared,
        LibraryFeature.shared,
        SettingsFeature.shared,
    ]

    private let network: PathNetworkStatus
    private let uploader: BackgroundUploader
    private let uploadSessionIdentifier: String
    private let logger = Logger(subsystem: "ai.cicada", category: "app")
    private var backgroundEventsCompletion: (() -> Void)?
    private var started = false

    private init() {
        let bundleIdentifier = Bundle.main.bundleIdentifier ?? "ai.cicada.sync"

        // 登录凭据：钥匙串里沿用旧版「Cicada 同步」的条目，覆盖安装后还能读到。
        credentials = CachedTokenStore(backing: KeychainTokenStore(service: "\(bundleIdentifier).device"))
        api = APIClient(credentials: credentials) { credential in
            Task { @MainActor in await AppEnvironment.shared.session.handleUnauthorized(credential) }
        }
        records = HTTPRecordsGateway(client: api)
        devices = HTTPDevicesGateway(client: api)
        usage = HTTPUsageStatsGateway(client: api)
        evolution = HTTPEvolutionGateway(client: api)
        images = ImageLoader(client: api)

        // 相册同步：目录名沿用旧版「Cicada 同步」的，覆盖安装后同步进度还在。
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
        uploadSessionIdentifier = "\(bundleIdentifier).upload"
        uploader = BackgroundUploader(identifier: uploadSessionIdentifier)
        engine = SyncEngine(
            store: store,
            library: photos,
            uploader: uploader,
            network: network,
            api: HTTPCicadaAPI.makeDefault(),
            tokens: credentials,
            keying: SHA256AssetKeying(),
            cache: cache,
            clock: SystemClock()
        )
        background = BackgroundSync(engine: engine, bundleIdentifier: bundleIdentifier)
        photoSyncReporter = PhotoSyncReporter(engine: engine, devices: devices)
        session = SessionStore(
            service: SessionService(
                gateway: HTTPSessionGateway(client: api),
                tokens: credentials,
                listeners: [engine]
            )
        )
        session.onStart = { credential in await AppEnvironment.shared.sessionDidStart(credential) }
        session.onEnd = { reason in await AppEnvironment.shared.sessionDidEnd(reason) }

        let engine = engine
        uploader.delegate.setResultHandler { key, outcome in
            await engine.handleUploadResult(key: key, outcome: outcome)
        }
        uploader.delegate.setEventsFinishedHandler {
            Task { @MainActor in AppEnvironment.shared.finishBackgroundEvents() }
        }
    }

    // MARK: - 生命周期

    /// 启动时调用一次（后台任务登记之后）：恢复登录，预约后台任务；网络变成 Wi-Fi 时同步一次。
    func start() {
        guard !started else { return }
        started = true
        for feature in features {
            feature.didFinishLaunching()
        }
        let engine = engine
        let background = background
        let session = session
        Task {
            // 相册同步发现令牌无效时，向服务器确认；确实失效就回到登录页。
            // 不等确认结果：处理后台上传结果时不能卡在网络请求上。
            await engine.setUnauthorizedHandler {
                Task { await session.refresh() }
            }
            await session.restore()
        }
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

    /// 回到前台：向服务器确认登录状态（取时区、发现令牌被撤销），补报同步开关，同步相册，通知各功能。
    func didBecomeActive() {
        let session = session
        let reporter = photoSyncReporter
        Task {
            await session.resume()
            if session.isSignedIn { await reporter.reportIfNeeded() }
        }
        Task { await foregroundSync() }
        for feature in features {
            Task { await feature.didBecomeActive() }
        }
    }

    /// 扫描相册并同步。
    func foregroundSync() async {
        let result = await engine.run(mode: .untilIdle)
        logger.info("前台同步：\(String(describing: result), privacy: .public)")
    }

    /// 系统在后台唤起 App，交回某个后台 `URLSession` 的结果。
    func handleBackgroundURLSessionEvents(identifier: String, completion: @escaping () -> Void) {
        if identifier == uploadSessionIdentifier {
            // 同步上传的会话在 init 里已经用同一个标识符重建了，结果会从它的代理回来。
            backgroundEventsCompletion = completion
            return
        }
        for feature in features
        where feature.handleBackgroundURLSessionEvents(identifier: identifier, completion: completion) {
            return
        }
        logger.error("没有功能认领后台会话 \(identifier, privacy: .public)")
        completion()
    }

    private func sessionDidStart(_ credential: Credential) async {
        Task { await photoSyncReporter.reportIfNeeded() }
        for feature in features {
            await feature.sessionDidStart(credential)
        }
    }

    private func sessionDidEnd(_ reason: SessionEndReason) async {
        images.removeAll()
        for feature in features {
            await feature.sessionDidEnd(reason)
        }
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
