import Foundation

/// 登录凭据：设备令牌和它对应的服务器（存在钥匙串里，App 和相册同步共用）。
///
/// JSON 格式和旧版「Cicada 同步」存的一样，覆盖安装后能读出旧令牌（旧令牌只能同步照片，
/// 调用其它接口会得到 401，App 随之回到登录页）。
public struct Credential: Sendable, Equatable, Codable {
    /// 服务器地址，如 `https://cicada.agentai.ac.cn`（只有 scheme、host、port）。
    public let server: URL
    /// 设备令牌（`Authorization: Bearer`）。
    public let token: String
    /// 服务器上的设备 ID。
    public let deviceId: String
    /// 设备名。
    public let deviceName: String

    /// 创建。
    public init(server: URL, token: String, deviceId: String, deviceName: String) {
        self.server = server
        self.token = token
        self.deviceId = deviceId
        self.deviceName = deviceName
    }
}
