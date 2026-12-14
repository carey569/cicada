import CicadaSyncApplication
import Foundation
import Network
import Security

/// 用 `NWPathMonitor` 判断网络：只有 Wi-Fi 且不是昂贵网络（个人热点）、不是受限网络（低数据模式）才算。
final class PathNetworkStatus: NetworkStatus, Sendable {
    private let monitor = NWPathMonitor()
    private let updates: AsyncStream<Bool>

    init() {
        let (stream, continuation) = AsyncStream.makeStream(of: Bool.self, bufferingPolicy: .bufferingNewest(1))
        updates = stream
        monitor.pathUpdateHandler = { path in
            continuation.yield(Self.isUnmeteredWiFi(path))
        }
        monitor.start(queue: DispatchQueue(label: "ai.cicada.sync.network"))
    }

    func isOnUnmeteredWiFi() async -> Bool {
        Self.isUnmeteredWiFi(monitor.currentPath)
    }

    /// 网络变化（只能有一个消费者）。
    var changes: AsyncStream<Bool> { updates }

    private static func isUnmeteredWiFi(_ path: NWPath) -> Bool {
        path.status == .satisfied && path.usesInterfaceType(.wifi) && !path.isExpensive && !path.isConstrained
    }
}

/// 钥匙串出错。
struct KeychainError: Error, CustomStringConvertible {
    let status: OSStatus

    var description: String {
        let message = SecCopyErrorMessageString(status, nil) as String? ?? "未知错误"
        return "钥匙串错误 \(status)：\(message)"
    }
}

/// 把设备令牌存进钥匙串。
///
/// 可访问性用「首次解锁后、仅本机」：手机锁着时后台任务也能读到，换机或从备份恢复不会带过去。
struct KeychainTokenStore: TokenStore {
    let service: String
    private let account = "device"

    func load() async throws -> Credential? {
        var query = baseQuery()
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data else { throw KeychainError(status: status) }
        return try JSONDecoder().decode(Credential.self, from: data)
    }

    func save(_ credential: Credential) async throws {
        let data = try JSONEncoder().encode(credential)
        SecItemDelete(baseQuery() as CFDictionary)
        var item = baseQuery()
        item[kSecValueData as String] = data
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else { throw KeychainError(status: status) }
    }

    func clear() async throws {
        let status = SecItemDelete(baseQuery() as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError(status: status) }
    }

    private func baseQuery() -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }
}
