import CicadaApplication
import CicadaDomain
import Foundation

/// 相册同步的路径和请求头（与后端约定一致）。
enum CicadaRoutes {
    static let lookup = "/api/v1/photo-sync/lookup"
    static let assets = "/api/v1/photo-sync/assets"
    static let takenAtHeader = "X-Cicada-Taken-At"
    static let fileNameHeader = "X-Cicada-File-Name"
    static let backfillHeader = "X-Cicada-Backfill"
}

/// 相册同步调用的接口：查询服务器已有的照片。走 ``APIClient``，用只走 Wi-Fi 的会话。
public struct HTTPCicadaAPI: CicadaAPI {
    private struct LookupIn: Encodable {
        let keys: [String]
    }

    private struct LookupOut: Decodable {
        let known: [String]
    }

    private let client: APIClient

    /// 创建。
    ///
    /// - Parameter session: 查询用的会话（应当只走 Wi-Fi：不用蜂窝、个人热点和低数据模式）。
    public init(session: URLSession) {
        // 凭据由引擎每次传进来；401 由引擎处理（记下需要重新登录并通知 App），这里不另外通知。
        client = APIClient(credentials: NoCredentials(), session: session)
    }

    /// 默认配置：只走 Wi-Fi，超时 30 秒，不缓存，不存 Cookie。
    public static func makeDefault() -> HTTPCicadaAPI {
        HTTPCicadaAPI(session: APIClient.makeSession(wifiOnly: true, timeout: 30))
    }

    public func lookup(keys: [String], credential: Credential) async throws -> Set<String> {
        var request = try APIRequest.post(CicadaRoutes.lookup, json: LookupIn(keys: keys))
            .authenticated(.credential(credential))
        request.timeout = 30
        do {
            return Set(try await client.send(request, as: LookupOut.self).known)
        } catch let error as APIError {
            throw Self.syncError(error)
        }
    }

    /// 统一的 ``APIError`` → 同步引擎认的 ``CicadaAPIError``。
    static func syncError(_ error: APIError) -> CicadaAPIError {
        if error.httpStatus == 401 { return .unauthorized }
        if error.isNetworkError { return .transport(error.message) }
        if (200..<300).contains(error.httpStatus) { return .invalidResponse }
        return .server(status: error.httpStatus, code: error.code, message: error.message)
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
        request.setValue("Bearer \(credential.token)", forHTTPHeaderField: APIHeader.authorization)
        request.setValue("1", forHTTPHeaderField: APIHeader.csrf)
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
        RFC3339.string(from: date, timeZone: timeZone)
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
