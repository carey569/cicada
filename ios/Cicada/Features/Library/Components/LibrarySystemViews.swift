import SafariServices
import SwiftUI
import UIKit

/// 要分享的本机文件（`sheet(item:)` 用）。
struct LibrarySharedFile: Identifiable {
    let url: URL

    var id: URL { url }
}

/// 系统分享面板（存到「文件」、存到相册、发给别人）。
struct LibraryShareSheet: UIViewControllerRepresentable {
    let items: [Any]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

/// 要在 App 里打开的网页（`fullScreenCover(item:)` 用）。只接受 http / https，其它地址 Safari 视图打不开。
struct LibraryWebPage: Identifiable {
    let url: URL

    var id: URL { url }

    /// 地址是 http(s) 时创建；否则为 nil。
    init?(_ text: String?) {
        guard let text, let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
            let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https", url.host() != nil
        else { return nil }
        self.url = url
    }
}

/// App 内的 Safari 视图。点「完成」时调用 `onDone`。
struct LibrarySafariView: UIViewControllerRepresentable {
    let url: URL
    let onDone: () -> Void

    func makeUIViewController(context: Context) -> SFSafariViewController {
        let controller = SFSafariViewController(url: url)
        controller.dismissButtonStyle = .done
        controller.delegate = context.coordinator
        return controller
    }

    func updateUIViewController(_ controller: SFSafariViewController, context: Context) {
        context.coordinator.onDone = onDone
    }

    func makeCoordinator() -> Coordinator {
        Coordinator(onDone: onDone)
    }

    /// 接 Safari 视图的「完成」。
    final class Coordinator: NSObject, SFSafariViewControllerDelegate {
        var onDone: () -> Void

        init(onDone: @escaping () -> Void) {
            self.onDone = onDone
        }

        func safariViewControllerDidFinish(_ controller: SFSafariViewController) {
            onDone()
        }
    }
}

/// 可以双指缩放、双击放大的图片（全屏看图）。
struct LibraryZoomableImage: UIViewRepresentable {
    let image: UIImage

    func makeUIView(context: Context) -> ZoomingScrollView {
        let view = ZoomingScrollView()
        view.imageView.image = image
        return view
    }

    func updateUIView(_ view: ZoomingScrollView, context: Context) {
        if view.imageView.image !== image {
            view.imageView.image = image
            view.setZoomScale(view.minimumZoomScale, animated: false)
        }
    }

    /// 放图片的滚动视图：缩放到最小时图片铺满整个视图（按比例完整显示）。
    final class ZoomingScrollView: UIScrollView, UIScrollViewDelegate {
        let imageView = UIImageView()

        override init(frame: CGRect) {
            super.init(frame: frame)
            delegate = self
            minimumZoomScale = 1
            maximumZoomScale = 5
            bouncesZoom = true
            showsHorizontalScrollIndicator = false
            showsVerticalScrollIndicator = false
            contentInsetAdjustmentBehavior = .never
            imageView.contentMode = .scaleAspectFit
            imageView.isUserInteractionEnabled = true
            imageView.accessibilityIgnoresInvertColors = true
            addSubview(imageView)
            let doubleTap = UITapGestureRecognizer(target: self, action: #selector(handleDoubleTap(_:)))
            doubleTap.numberOfTapsRequired = 2
            addGestureRecognizer(doubleTap)
        }

        @available(*, unavailable)
        required init?(coder: NSCoder) {
            nil
        }

        override func layoutSubviews() {
            super.layoutSubviews()
            if zoomScale == minimumZoomScale {
                imageView.frame = bounds
                contentSize = bounds.size
            }
        }

        func viewForZooming(in scrollView: UIScrollView) -> UIView? {
            imageView
        }

        @objc private func handleDoubleTap(_ recognizer: UITapGestureRecognizer) {
            if zoomScale > minimumZoomScale {
                setZoomScale(minimumZoomScale, animated: true)
                return
            }
            let point = recognizer.location(in: imageView)
            let scale = min(maximumZoomScale, 2.5)
            let size = CGSize(width: bounds.width / scale, height: bounds.height / scale)
            zoom(
                to: CGRect(origin: CGPoint(x: point.x - size.width / 2, y: point.y - size.height / 2), size: size),
                animated: true)
        }
    }
}
