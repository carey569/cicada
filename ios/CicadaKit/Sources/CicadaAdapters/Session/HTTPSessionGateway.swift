import CicadaApplication
import CicadaDomain
import Foundation

/// 用 HTTP 实现的登录接口。
public struct HTTPSessionGateway: SessionGateway {
    private let client: APIClient

    /// 创建。
    public init(client: APIClient) {
        self.client = client
    }

    public func registerDevice(server: URL, password: String, name: String) async throws -> Credential {
        let body = IssueDeviceBody(password: password, name: name, scope: DeviceScope.app.rawValue)
        let request = try APIRequest.post("/api/v1/devices", json: body).authenticated(.anonymous(server: server))
        let device = try await client.send(request, as: IssuedDeviceDTO.self)
        return Credential(server: server, token: device.token, deviceId: device.id, deviceName: device.name)
    }

    public func currentSession() async throws -> SessionInfo {
        try await client.send(.get("/api/v1/auth/me"), as: MeDTO.self).toDomain()
    }

    public func logout() async throws {
        try await client.send(.post("/api/v1/auth/logout"))
    }
}

/// 用 HTTP 实现的设备管理接口。
public struct HTTPDevicesGateway: DevicesGateway {
    private let client: APIClient

    /// 创建。
    public init(client: APIClient) {
        self.client = client
    }

    public func devices() async throws -> [Device] {
        try await client.send(.get("/api/v1/devices"), as: DeviceListDTO.self).items.map { $0.toDomain() }
    }

    public func revoke(deviceId: String) async throws {
        try await client.send(.delete("/api/v1/devices/\(APIPath.segment(deviceId))"))
    }

    @discardableResult
    public func setPhotoSyncEnabled(_ enabled: Bool) async throws -> Device {
        let request = try APIRequest.patch("/api/v1/devices/current", json: DevicePatchBody(photoSyncEnabled: enabled))
        return try await client.send(request, as: DeviceDTO.self).toDomain()
    }
}
