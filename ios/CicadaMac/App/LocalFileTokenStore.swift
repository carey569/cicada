import CicadaApplication
import Foundation
import os

/// macOS 本机登录凭据存储（`~/Library/Application Support/Cicada/credential.json`，仅当前用户 0600 可读写）。
///
/// 本地 ad-hoc 签名的 macOS 应用无 7 天过期限制；使用受限权限的本机凭据文件可避免每次重新编译安装时
/// 触发系统钥匙串反复弹窗询问密码。
public actor LocalFileTokenStore: TokenStore {
    private let fileURL: URL
    private let logger = Logger(subsystem: "ai.cicada.mac", category: "token-store")

    public init(directory: URL? = nil) {
        let base: URL
        if let directory {
            base = directory
        } else {
            let appSupport =
                FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
                ?? FileManager.default.homeDirectoryForCurrentUser.appending(path: "Library/Application Support")
            base = appSupport.appending(path: "Cicada", directoryHint: .isDirectory)
        }
        fileURL = base.appending(path: "credential.json", directoryHint: .notDirectory)
    }

    public func load() async throws -> Credential? {
        guard FileManager.default.fileExists(atPath: fileURL.path(percentEncoded: false)) else {
            return nil
        }
        let data = try Data(contentsOf: fileURL)
        return try JSONDecoder().decode(Credential.self, from: data)
    }

    public func save(_ credential: Credential) async throws {
        let dir = fileURL.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let data = try JSONEncoder().encode(credential)
        try data.write(to: fileURL, options: [.atomic])
        do {
            try FileManager.default.setAttributes(
                [.posixPermissions: NSNumber(value: 0o600)],
                ofItemAtPath: fileURL.path(percentEncoded: false)
            )
        } catch {
            logger.notice("设置凭据文件权限失败：\(String(describing: error), privacy: .public)")
        }
    }

    public func clear() async throws {
        guard FileManager.default.fileExists(atPath: fileURL.path(percentEncoded: false)) else { return }
        try FileManager.default.removeItem(at: fileURL)
    }
}
