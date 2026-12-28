import AppKit
import CicadaAdapters
import SwiftUI

/// 带鉴权和内存缓存的 macOS 图片加载器。
@MainActor
final class MacImageLoader {
    private let client: APIClient
    private let cache = NSCache<NSString, NSImage>()
    private var inFlight: [String: Task<NSImage?, Never>] = [:]

    init(client: APIClient) {
        self.client = client
        cache.countLimit = 200
    }

    func cached(path: String) -> NSImage? {
        cache.object(forKey: path as NSString)
    }

    func image(for path: String) async -> NSImage? {
        if let existing = cache.object(forKey: path as NSString) {
            return existing
        }
        if let running = inFlight[path] {
            return await running.value
        }
        let api = client
        let task = Task<NSImage?, Never> {
            let request = APIRequest(
                method: .get,
                path: path,
                timeout: 30,
                headers: ["Accept": "*/*"]
            )
            guard let (data, _) = try? await api.data(for: request),
                let image = NSImage(data: data)
            else {
                return nil
            }
            return image
        }
        inFlight[path] = task
        let result = await task.value
        inFlight.removeValue(forKey: path)
        if let result {
            cache.setObject(result, forKey: path as NSString)
        }
        return result
    }

    func clear() {
        cache.removeAllObjects()
    }
}

/// 带鉴权的远程图片展示组件（支持缩略图与原图）。
struct MacRemoteImage: View {
    let path: String
    var contentMode: ContentMode = .fill
    var loader: MacImageLoader

    @State private var image: NSImage?
    @State private var failed = false

    var body: some View {
        Group {
            if let image {
                Image(nsImage: image)
                    .resizable()
                    .aspectRatio(contentMode: contentMode)
            } else if failed {
                ZStack {
                    Color.secondary.opacity(0.08)
                    Image(systemName: "photo")
                        .foregroundStyle(.tertiary)
                }
            } else {
                ZStack {
                    Color.secondary.opacity(0.08)
                    ProgressView()
                        .controlSize(.small)
                }
            }
        }
        .task(id: path) {
            failed = false
            if let cached = loader.cached(path: path) {
                image = cached
                return
            }
            let loaded = await loader.image(for: path)
            if let loaded {
                image = loaded
            } else {
                failed = true
            }
        }
    }
}
