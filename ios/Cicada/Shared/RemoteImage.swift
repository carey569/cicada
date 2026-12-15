import SwiftUI
import UIKit

/// 带令牌显示服务器上的一张图（缩略图、预览、原图），用 ``ImageLoader`` 加载和缓存。
///
/// ```swift
/// RemoteImage(record.file?.thumbnailPath)
///     .frame(width: 64, height: 64)
///     .clipShape(.rect(cornerRadius: 8))
/// ```
///
/// 大图（预览、原图）传 `maxPixelSize`，按显示尺寸缩小后再放进内存。
struct RemoteImage: View {
    private let path: String?
    private let contentMode: ContentMode
    private let maxPixelSize: CGFloat?
    @State private var image: UIImage?
    @State private var failed = false

    /// 创建。
    ///
    /// - Parameters:
    ///   - path: 服务器根路径下的地址；nil 时显示占位图。
    ///   - contentMode: 填满（裁掉多余的）还是完整显示。
    ///   - maxPixelSize: 解码时把长边缩到这么多像素；nil 按原尺寸。
    init(_ path: String?, contentMode: ContentMode = .fill, maxPixelSize: CGFloat? = nil) {
        self.path = path
        self.contentMode = contentMode
        self.maxPixelSize = maxPixelSize
        _image = State(
            initialValue: path.flatMap {
                AppEnvironment.shared.images.cachedImage(path: $0, maxPixelSize: maxPixelSize)
            }
        )
    }

    var body: some View {
        ZStack {
            if let image {
                Image(uiImage: image)
                    .resizable()
                    .aspectRatio(contentMode: contentMode)
            } else {
                Rectangle()
                    .fill(.quaternary)
                    .overlay {
                        if failed || path == nil {
                            Image(systemName: "photo")
                                .foregroundStyle(.secondary)
                        } else {
                            ProgressView()
                        }
                    }
            }
        }
        .task(id: path) { await load() }
    }

    private func load() async {
        guard let path else {
            image = nil
            return
        }
        failed = false
        do {
            image = try await AppEnvironment.shared.images.image(path: path, maxPixelSize: maxPixelSize)
        } catch is CancellationError {
            return
        } catch {
            image = nil
            failed = true
        }
    }
}
