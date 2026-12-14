import CicadaSyncApplication
import CicadaSyncDomain
import Foundation

/// 服务器统一响应体 `{code, message, data, requestId}`。
struct Envelope<Payload: Decodable>: Decodable {
    let code: String
    let message: String?
    let data: Payload?
    let requestId: String?
}

/// 只关心 code 和 message 的响应体（错误响应）。
struct ErrorEnvelope: Decodable {
    let code: String
    let message: String?
}

/// 路径和请求头（与后端约定一致）。
enum CicadaRoutes {
    static let devices = "api/v1/devices"
    static let lookup = "api/v1/photo-sync/lookup"
    static let assets = "api/v1/photo-sync/assets"
    static let csrfHeader = "X-Cicada-Csrf"
    static let takenAtHeader = "X-Cicada-Taken-At"
    static let fileNameHeader = "X-Cicada-File-Name"
    static let backfillHeader = "X-Cicada-Backfill"
}

/// 用普通 `URLSession` 调用的接口：登录设备、查询服务器已有的照片。
public struct HTTPCicadaAPI: CicadaAPI {
    private struct DeviceIn: Encodable {
        let password: String
        let name: String
    }

    private struct DeviceOut: Decodable {
        let id: String
        let name: String
        let token: String
    }

    private struct LookupIn: Encodable {
        let keys: [String]
    }

    private struct LookupOut: Decodable {
        let known: [String]
    }

    private let session: URLSession
    private let meteredSafeSession: URLSession

    /// 创建。
    ///
    /// - Parameters:
    ///   - session: 登录用（任何网络都可以）。
    ///   - meteredSafeSession: 查询用（只走 Wi-Fi：不用蜂窝、个人热点和低数据模式）。
    public init(session: URLSession, meteredSafeSession: URLSession) {
        self.session = session
        self.meteredSafeSession = meteredSafeSession
    }

    /// 默认配置：超时 30 秒，不缓存，不存 Cookie。
    public static func makeDefault() -> HTTPCicadaAPI {
        let base = URLSessionConfiguration.ephemeral
        base.timeoutIntervalForRequest = 30
        base.httpShouldSetCookies = false
        let wifiOnly = URLSessionConfiguration.ephemeral
        wifiOnly.timeoutIntervalForRequest = 30
        wifiOnly.httpShouldSetCookies = false
        wifiOnly.allowsCellularAccess = false
        wifiOnly.allowsExpensiveNetworkAccess = false
        wifiOnly.allowsConstrainedNetworkAccess = false
        return HTTPCicadaAPI(
            session: URLSession(configuration: base), meteredSafeSession: URLSession(configuration: wifiOnly))
    }

    public func registerDevice(server: URL, password: String, name: String) async throws -> Credential {
        var request = URLRequest(url: server.appending(path: CicadaRoutes.devices))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("1", forHTTPHeaderField: CicadaRoutes.csrfHeader)
        request.httpBody = try JSONEncoder().encode(DeviceIn(password: password, name: String(name.prefix(64))))
        let (data, response) = try await send(request, on: session)
        switch response.statusCode {
        case 200, 201:
            let device: DeviceOut = try Self.decodeOK(data)
            return Credential(server: server, token: device.token, deviceId: device.id, deviceName: device.name)
        case 401:
            throw CicadaAPIError.loginFailed
        case 429:
            let retryAfter = response.value(forHTTPHeaderField: "Retry-After").flatMap { Int($0) }
            throw CicadaAPIError.throttled(retryAfter: retryAfter)
        case 409 where Self.errorCode(data) == "PASSWORD_NOT_SET":
            throw CicadaAPIError.passwordNotSet
        default:
            throw Self.serverError(status: response.statusCode, data: data)
        }
    }

    public func lookup(keys: [String], credential: Credential) async throws -> Set<String> {
        var request = URLRequest(url: credential.server.appending(path: CicadaRoutes.lookup))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("1", forHTTPHeaderField: CicadaRoutes.csrfHeader)
        request.setValue("Bearer \(credential.token)", forHTTPHeaderField: "Authorization")
        request.httpBody = try JSONEncoder().encode(LookupIn(keys: keys))
        let (data, response) = try await send(request, on: meteredSafeSession)
        switch response.statusCode {
        case 200:
            let result: LookupOut = try Self.decodeOK(data)
            return Set(result.known)
        case 401:
            throw CicadaAPIError.unauthorized
        default:
            throw Self.serverError(status: response.statusCode, data: data)
        }
    }

    private func send(_ request: URLRequest, on session: URLSession) async throws -> (Data, HTTPURLResponse) {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch let error as URLError {
            throw CicadaAPIError.transport(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else { throw CicadaAPIError.invalidResponse }
        return (data, http)
    }

    static func decodeOK<Payload: Decodable>(_ data: Data) throws -> Payload {
        guard let envelope = try? JSONDecoder().decode(Envelope<Payload>.self, from: data),
            envelope.code == "OK", let payload = envelope.data
        else { throw CicadaAPIError.invalidResponse }
        return payload
    }

    static func errorCode(_ data: Data) -> String? {
        (try? JSONDecoder().decode(ErrorEnvelope.self, from: data))?.code
    }

    static func serverError(status: Int, data: Data) -> CicadaAPIError {
        guard let envelope = try? JSONDecoder().decode(ErrorEnvelope.self, from: data) else {
            return .server(
                status: status, code: "HTTP_\(status)", message: HTTPURLResponse.localizedString(forStatusCode: status))
        }
        return .server(status: status, code: envelope.code, message: envelope.message ?? envelope.code)
    }
}

/// 生成上传请求：`PUT /api/v1/photo-sync/assets/{key}`，请求体由系统从文件读取。
public enum UploadRequestBuilder {
    /// 文件名请求头允许不编码的字符（RFC 3986 的 unreserved）。
    private static let fileNameAllowed = CharacterSet(
        charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    )

    /// 生成请求。
    ///
    /// - Parameter timeZone: 拍摄时间按哪个时区写（默认手机当前时区）。
    public static func request(for job: UploadJob, credential: Credential, timeZone: TimeZone = .current) -> URLRequest
    {
        let url = credential.server.appending(path: "\(CicadaRoutes.assets)/\(job.key)")
        var request = URLRequest(url: url)
        request.httpMethod = "PUT"
        request.setValue("Bearer \(credential.token)", forHTTPHeaderField: "Authorization")
        request.setValue("1", forHTTPHeaderField: CicadaRoutes.csrfHeader)
        request.setValue(job.mimeType, forHTTPHeaderField: "Content-Type")
        if let takenAt = job.takenAt {
            request.setValue(rfc3339(takenAt, timeZone: timeZone), forHTTPHeaderField: CicadaRoutes.takenAtHeader)
        }
        if let encoded = job.fileName.addingPercentEncoding(withAllowedCharacters: fileNameAllowed), !encoded.isEmpty {
            request.setValue(encoded, forHTTPHeaderField: CicadaRoutes.fileNameHeader)
        }
        if job.isBackfill {
            request.setValue("1", forHTTPHeaderField: CicadaRoutes.backfillHeader)
        }
        return request
    }

    /// 带时区的 RFC 3339 时间，如 `2026-12-14T16:05:09+08:00`。
    static func rfc3339(_ date: Date, timeZone: TimeZone) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        formatter.timeZone = timeZone
        return formatter.string(from: date)
    }
}

/// 把一次上传的 HTTP 结果归类成 ``UploadOutcome``。
public enum UploadResponseClassifier {
    private struct AssetOut: Decodable {
        let status: String
        let recordId: String?
    }

    /// 归类。
    ///
    /// - Parameters:
    ///   - statusCode: HTTP 状态码；没有收到响应时为 nil。
    ///   - body: 响应体。
    ///   - error: 传输错误。
    public static func classify(statusCode: Int?, body: Data, error: (any Error)?) -> UploadOutcome {
        if let error {
            if let urlError = error as? URLError, urlError.code == .cancelled {
                return .cancelled
            }
            return .retryable(reason: "网络错误：\(error.localizedDescription)")
        }
        guard let statusCode else { return .retryable(reason: "没有收到服务器响应") }
        switch statusCode {
        case 200, 201:
            guard let envelope = try? JSONDecoder().decode(Envelope<AssetOut>.self, from: body),
                envelope.code == "OK", let data = envelope.data,
                let status = ServerStatus(rawValue: data.status)
            else { return .retryable(reason: "服务器响应格式不对") }
            return .uploaded(status, recordId: data.recordId)
        case 401:
            return .unauthorized
        case 400, 413, 415:
            let envelope = try? JSONDecoder().decode(ErrorEnvelope.self, from: body)
            let code = envelope?.code ?? "HTTP_\(statusCode)"
            return .rejected(code: code, message: envelope?.message ?? code)
        default:
            let envelope = try? JSONDecoder().decode(ErrorEnvelope.self, from: body)
            let code = envelope?.code ?? "HTTP_\(statusCode)"
            return .retryable(reason: "服务器暂时无法处理：\(envelope?.message ?? code)（\(code)）")
        }
    }
}
