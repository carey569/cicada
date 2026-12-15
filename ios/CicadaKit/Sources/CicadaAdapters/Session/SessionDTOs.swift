import CicadaApplication
import CicadaDomain
import Foundation

/// `POST /devices` 的请求体（identity `IssueDeviceIn`）。
struct IssueDeviceBody: Encodable {
    let password: String
    let name: String
    let scope: String
}

/// 一台设备（identity `DeviceOut`）。
public struct DeviceDTO: Decodable, Sendable {
    public let id: String
    public let name: String
    public let scope: String
    public let createdAt: Date
    public let lastUsedAt: Date?
    public let photoSyncEnabled: Bool
    public let photoSyncSeenAt: Date?
    public let current: Bool?

    /// 转成领域模型。不认识的权限按「仅相册同步」处理。
    public func toDomain() -> Device {
        Device(
            id: id,
            name: name,
            scope: DeviceScope(rawValue: scope) ?? .photoSync,
            createdAt: createdAt,
            lastUsedAt: lastUsedAt,
            photoSyncEnabled: photoSyncEnabled,
            photoSyncSeenAt: photoSyncSeenAt,
            isCurrent: current ?? false
        )
    }
}

/// 签发结果（identity `IssuedDeviceOut`）：设备 + 只返回这一次的令牌。
struct IssuedDeviceDTO: Decodable {
    let id: String
    let name: String
    let token: String
}

/// 设备列表（identity `DeviceListOut`）。
struct DeviceListDTO: Decodable {
    let items: [DeviceDTO]
}

/// `PATCH /devices/current` 的请求体（identity `DevicePatchIn`）。
struct DevicePatchBody: Encodable {
    let photoSyncEnabled: Bool
}

/// 当前登录状态（identity `MeOut`）。
struct MeDTO: Decodable {
    let authenticated: Bool?
    let expiresAt: Date?
    let timezone: String

    func toDomain() -> SessionInfo {
        SessionInfo(timeZoneIdentifier: timezone, expiresAt: expiresAt)
    }
}
