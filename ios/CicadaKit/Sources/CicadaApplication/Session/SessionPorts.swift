import CicadaDomain
import Foundation

/// 读当前登录凭据（HTTP 客户端每个请求都要读）。
public protocol CredentialProvider: Sendable {
    /// 读取；没登录时返回 nil。
    func load() async throws -> Credential?
}

/// 登录凭据的保存位置（钥匙串）。App 和相册同步共用同一条。
public protocol TokenStore: CredentialProvider {
    /// 保存。
    func save(_ credential: Credential) async throws
    /// 删除。
    func clear() async throws
}

/// 登录相关的接口。
public protocol SessionGateway: Sendable {
    /// 用登录密码换一个 `app` 权限的设备令牌（`POST /devices`，不需要登录）。
    ///
    /// - Parameters:
    ///   - server: 规范过的服务器地址。
    ///   - password: 网页版的登录密码。
    ///   - name: 设备名（1–64 个字符）。
    /// - Throws: ``APIError``：`LOGIN_FAILED`、`LOGIN_THROTTLED`（带 ``APIError/retryAfter``）、`PASSWORD_NOT_SET` 等。
    func registerDevice(server: URL, password: String, name: String) async throws -> Credential

    /// 当前登录状态和用户时区（`GET /auth/me`）。令牌无效时抛出 401 的 ``APIError``。
    func currentSession() async throws -> SessionInfo

    /// 撤销当前设备令牌（`POST /auth/logout`）。
    func logout() async throws
}

/// 设备管理接口（「我」页的设备列表、相册同步开关）。
public protocol DevicesGateway: Sendable {
    /// 有效的设备（`GET /devices`），``Device/isCurrent`` 标出本机。
    func devices() async throws -> [Device]

    /// 撤销一台设备（`DELETE /devices/{id}`）。
    func revoke(deviceId: String) async throws

    /// 报告本机的「自动同步」开关（`PATCH /devices/current`）。
    @discardableResult
    func setPhotoSyncEnabled(_ enabled: Bool) async throws -> Device
}

/// 登录状态变化时要跟着处理的（相册同步引擎）。
public protocol SessionListener: Sendable {
    /// 登录有效：刚登录，或者服务器确认了令牌还有效。可能重复调用，实现要幂等。
    func sessionIsActive(_ credential: Credential) async

    /// 退出登录或令牌失效（钥匙串里的凭据已经删了）。
    func sessionDidEnd(_ credential: Credential) async
}
