import CicadaSyncDomain
import Foundation

/// 相册（PhotoKit 实现在 App target 里）。
public protocol PhotoLibrary: Sendable {
    /// 当前的相册权限。
    func access() async -> PhotoAccess

    /// 当前的变更令牌（序列化后的 `PHPersistentChangeToken`）。全量扫描前先取，扫描完存下来。
    func currentChangeToken() async throws -> Data

    /// 全部图片，从新到旧。
    func allImages() async throws -> [DiscoveredAsset]

    /// 某个令牌以来的变化。
    ///
    /// - Throws: ``PhotoLibraryError/changeTokenExpired``：令牌太旧，要退回全量扫描。
    func changes(since token: Data) async throws -> PhotoChanges

    /// 把原图导出到 `directory/baseName.扩展名`。
    ///
    /// - Throws: ``PhotoLibraryError/unsupportedType(_:)``、``PhotoLibraryError/assetMissing``，
    ///   以及其它可以重试的错误（比如从 iCloud 下载失败）。
    func exportOriginal(localIdentifier: String, into directory: URL, baseName: String) async throws
        -> ExportedOriginal
}

/// 相册适配器抛出的、需要用例区别对待的错误。
public enum PhotoLibraryError: Error, Equatable {
    /// 变更令牌过期，要全量扫描。
    case changeTokenExpired
    /// 照片已经不在相册里了。
    case assetMissing
    /// 不是服务器接收的格式（参数是系统给的类型标识）。
    case unsupportedType(String)
}

/// 系统后台上传（background `URLSession` 实现在 App target 里）。结果通过 ``SyncEngine/handleUploadResult(key:outcome:)`` 回来。
public protocol Uploader: Sendable {
    /// 交给系统上传。
    func enqueue(_ job: UploadJob, credential: Credential) async throws

    /// 系统里还在排队或上传中的 key。
    func activeKeys() async -> Set<String>

    /// 取消所有上传。
    func cancelAll() async
}

/// 本地同步队列（SQLite）。
public protocol SyncStore: Sendable {
    /// 写入新发现的照片，已有的 key 不动；返回新增了几个。
    func insert(_ items: [SyncItem]) async throws -> Int

    /// 按 key 取。
    func item(forKey key: String) async throws -> SyncItem?

    /// 保存已有的同步项（按 key 更新；不存在的 key 忽略，避免把刚删掉的项写回来）。
    func save(_ item: SyncItem) async throws

    /// 一次保存多个（同一个事务）。
    func saveAll(_ items: [SyncItem]) async throws

    /// 删除。
    func delete(keys: [String]) async throws

    /// 删除全部同步项（换了服务器时）。
    func deleteAll() async throws

    /// 某些状态的全部同步项。
    func items(withStatuses statuses: Set<SyncStatus>) async throws -> [SyncItem]

    /// 还没问过服务器的 `pending` 项，从新到旧。
    func itemsNeedingLookup(limit: Int) async throws -> [SyncItem]

    /// 可以导出的：`pending`、问过服务器、不在退避期，从新到旧。
    ///
    /// - Parameter recentOnly: 不为 nil 时只看最新的这么多张（调试开关）。
    func exportCandidates(now: Date, limit: Int, recentOnly: Int?) async throws -> [SyncItem]

    /// 可以交给系统上传的：`exported`、不在退避期，从新到旧。
    func uploadCandidates(now: Date, limit: Int) async throws -> [SyncItem]

    /// `exported` 和 `uploading` 的原图占了多少缓存。
    func cacheUsage() async throws -> CacheUsage

    /// 各状态的数量。
    func counts() async throws -> [SyncStatus: Int]

    /// 失败和跳过的，最近的在前。
    func problems(limit: Int) async throws -> [SyncItem]

    /// 读一个设置项。
    func meta(_ key: MetaKey) async throws -> String?

    /// 写一个设置项；nil 表示删除。
    func setMeta(_ key: MetaKey, _ value: String?) async throws
}

/// 存在同步队列里的设置项。
public enum MetaKey: String, Sendable, CaseIterable {
    /// 「自动同步」开关（"1" / "0"）。
    case enabled
    /// 调试开关「只同步最近 20 张」。
    case recentOnly = "recent_only"
    /// 第一次打开自动同步的时间（Unix 秒）。
    case syncStartedAt = "sync_started_at"
    /// 服务器说令牌无效（"1"）。
    case needsReauth = "needs_reauth"
    /// 相册变更令牌（base64）。
    case changeToken = "change_token"
    /// 最近一次有照片传完的时间（Unix 秒）。
    case lastSuccessAt = "last_success_at"
}

/// 当前网络。
public protocol NetworkStatus: Sendable {
    /// 是否在 Wi-Fi 下，且不是昂贵网络（个人热点）或受限网络（低数据模式）。
    func isOnUnmeteredWiFi() async -> Bool
}

/// Cicada 服务器接口（除了上传：上传走系统后台上传）。
public protocol CicadaAPI: Sendable {
    /// 用登录密码换设备令牌（`POST /api/v1/devices`）。
    func registerDevice(server: URL, password: String, name: String) async throws -> Credential

    /// 服务器已经有哪些 key（`POST /api/v1/photo-sync/lookup`）。空数组可用来检查令牌是否有效。
    func lookup(keys: [String], credential: Credential) async throws -> Set<String>
}

/// 服务器接口的错误。
public enum CicadaAPIError: Error, Equatable {
    /// 密码不对。
    case loginFailed
    /// 登录失败次数太多，`retryAfter` 秒后再试。
    case throttled(retryAfter: Int?)
    /// 服务器还没设置登录密码。
    case passwordNotSet
    /// 令牌无效或被撤销。
    case unauthorized
    /// 其它业务错误。
    case server(status: Int, code: String, message: String)
    /// 响应不是约定的格式。
    case invalidResponse
    /// 网络错误。
    case transport(String)
}

/// 设备令牌的保存位置（钥匙串）。
public protocol TokenStore: Sendable {
    /// 读取；没有时返回 nil。
    func load() async throws -> Credential?
    /// 保存。
    func save(_ credential: Credential) async throws
    /// 删除。
    func clear() async throws
}

/// 计算服务器认的 key。
public protocol AssetKeying: Sendable {
    /// `localIdentifier` → key。
    func key(for localIdentifier: String) -> String
}

/// 缓存目录（已导出、等上传的原图）。
public protocol CacheDirectory: Sendable {
    /// 目录本身。
    var url: URL { get }
    /// 目录里某个文件的地址。
    func fileURL(named name: String) -> URL
    /// 删除一个文件（不存在也不报错）。
    func remove(named name: String)
    /// 文件是否存在。
    func exists(named name: String) -> Bool
    /// 目录里全部文件名。
    func fileNames() -> [String]
}

/// 时钟（不叫 `Clock`，免得和标准库的 `Clock` 协议重名）。
public protocol SyncClock: Sendable {
    /// 当前时间。
    func now() -> Date
}
