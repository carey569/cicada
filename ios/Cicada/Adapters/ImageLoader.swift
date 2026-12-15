import CicadaAdapters
import Foundation
import ImageIO
import UIKit

/// 图片解不出来。
enum ImageLoaderError: Error {
    /// 不是能解码的图片。
    case undecodable
}

/// 带令牌加载服务器上的图片（缩略图、预览、原图），内存加磁盘两级缓存。
///
/// - 磁盘：`URLCache`（Caches/Images，300 MB），请求用 `.returnCacheDataElseLoad`：记录的图片不会变，
///   缓存过的不再联网，离线也能看。缩略图服务器给的缓存期是 7 天。
/// - 内存：解码好的 `UIImage`（`NSCache`，64 MB），同一张图同时只请求一次。
/// - 退出登录时 ``removeAll()``。
///
/// 地址用记录模型里的路径：`RecordFile.thumbnailPath`、`displayPath`、`downloadPath`。
@MainActor
final class ImageLoader {
    private let client: APIClient
    private let urlCache: URLCache
    private let memory = NSCache<NSString, UIImage>()
    private var inFlight: [String: Task<UIImage, any Error>] = [:]

    /// 创建。
    ///
    /// - Parameter client: 普通请求的客户端（复用它的凭据和 401 处理，换成带缓存的会话）。
    init(client: APIClient) {
        let directory = URL.cachesDirectory.appending(path: "Images", directoryHint: .isDirectory)
        urlCache = URLCache(memoryCapacity: 16 << 20, diskCapacity: 300 << 20, directory: directory)
        let configuration = URLSessionConfiguration.default
        configuration.urlCache = urlCache
        configuration.requestCachePolicy = .returnCacheDataElseLoad
        configuration.httpShouldSetCookies = false
        configuration.httpCookieAcceptPolicy = .never
        configuration.timeoutIntervalForRequest = 30
        configuration.httpMaximumConnectionsPerHost = 4
        self.client = client.using(session: URLSession(configuration: configuration))
        memory.totalCostLimit = 64 << 20
    }

    /// 内存里已经有的图（列表首次显示时同步取，避免闪一下）。
    func cachedImage(path: String, maxPixelSize: CGFloat? = nil) -> UIImage? {
        memory.object(forKey: Self.key(path, maxPixelSize) as NSString)
    }

    /// 加载一张图。
    ///
    /// - Parameters:
    ///   - path: 服务器根路径下的地址，如 `/api/v1/records/12/thumbnail`。
    ///   - maxPixelSize: 解码时把长边缩到这么多像素（大图省内存）；nil 按原尺寸。
    /// - Throws: `APIError`（401 时已经通知会话）、``ImageLoaderError``、`CancellationError`。
    func image(path: String, maxPixelSize: CGFloat? = nil) async throws -> UIImage {
        let key = Self.key(path, maxPixelSize)
        if let cached = memory.object(forKey: key as NSString) { return cached }
        if let running = inFlight[key] { return try await running.value }
        let client = client
        let task = Task<UIImage, any Error> {
            var request = APIRequest.get(path)
            request.cachePolicy = .returnCacheDataElseLoad
            request.timeout = 30
            let (data, _) = try await client.data(for: request)
            return try await Task.detached(priority: .userInitiated) {
                try Self.decode(data, maxPixelSize: maxPixelSize)
            }.value
        }
        inFlight[key] = task
        defer { inFlight[key] = nil }
        let image = try await task.value
        memory.setObject(image, forKey: key as NSString, cost: Self.cost(of: image))
        return image
    }

    /// 清掉内存和磁盘缓存（退出登录时）。
    func removeAll() {
        for task in inFlight.values { task.cancel() }
        inFlight = [:]
        memory.removeAllObjects()
        urlCache.removeAllCachedResponses()
    }

    private static func key(_ path: String, _ maxPixelSize: CGFloat?) -> String {
        maxPixelSize.map { "\(path)#\(Int($0))" } ?? path
    }

    private static func cost(of image: UIImage) -> Int {
        guard let cgImage = image.cgImage else { return 1 }
        return cgImage.bytesPerRow * cgImage.height
    }

    /// 用 ImageIO 解码（按 EXIF 方向转正，可以顺便缩小），在后台线程调用。
    private nonisolated static func decode(_ data: Data, maxPixelSize: CGFloat?) throws -> UIImage {
        let sourceOptions = [kCGImageSourceShouldCache: false] as CFDictionary
        guard let source = CGImageSourceCreateWithData(data as CFData, sourceOptions) else {
            throw ImageLoaderError.undecodable
        }
        var options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
        ]
        if let maxPixelSize {
            options[kCGImageSourceThumbnailMaxPixelSize] = maxPixelSize
        }
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else {
            throw ImageLoaderError.undecodable
        }
        return UIImage(cgImage: image)
    }
}
