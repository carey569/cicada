import CicadaApplication
import Foundation
import Security

/// 钥匙串出错。
public struct KeychainError: Error, CustomStringConvertible, Sendable {
    /// 系统返回的错误码。
    public let status: OSStatus

    /// 创建。
    public init(status: OSStatus) {
        self.status = status
    }

    public var description: String {
        let message = SecCopyErrorMessageString(status, nil) as String? ?? "未知错误"
        return "钥匙串错误 \(status)：\(message)"
    }
}

/// 把设备令牌存进钥匙串（主 App 和分享扩展通过同一个 `service` 与共享钥匙串访问组共用）。
///
/// 可访问性用「首次解锁后、仅本机」：手机锁着时后台任务也能读到，换机或从备份恢复不会带过去。
public struct KeychainTokenStore: TokenStore {
    /// 钥匙串服务名（例如 `cn.ac.agentai.cicada.sync.device`）。
    public let service: String
    /// 共享钥匙串访问组；为 `nil` 时由系统按 entitlements 里的第一个 `keychain-access-groups` 处理。
    public let accessGroup: String?
    private let account = "device"

    /// 创建。
    public init(service: String, accessGroup: String? = nil) {
        self.service = service
        self.accessGroup = accessGroup
    }

    public func load() async throws -> Credential? {
        var query = baseQuery()
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data else { throw KeychainError(status: status) }
        return try JSONDecoder().decode(Credential.self, from: data)
    }

    public func save(_ credential: Credential) async throws {
        let data = try JSONEncoder().encode(credential)
        SecItemDelete(baseQuery() as CFDictionary)
        var item = baseQuery()
        item[kSecValueData as String] = data
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else { throw KeychainError(status: status) }
    }

    public func clear() async throws {
        let status = SecItemDelete(baseQuery() as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError(status: status) }
    }

    private func baseQuery() -> [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        if let accessGroup, !accessGroup.isEmpty {
            query[kSecAttrAccessGroup as String] = accessGroup
        }
        return query
    }
}
