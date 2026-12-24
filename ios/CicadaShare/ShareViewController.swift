import SwiftUI
import UIKit

/// 分享扩展入口控制器：把 SwiftUI 分享表单嵌入系统分享面板，并把完成/取消回传给宿主 App。
@objc(ShareViewController)
@MainActor
final class ShareViewController: UIViewController {
    private let model = ShareModel()

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemGroupedBackground

        model.onComplete = { [weak self] in
            self?.extensionContext?.completeRequest(returningItems: nil)
        }
        model.onCancel = { [weak self] in
            let error = NSError(domain: NSCocoaErrorDomain, code: NSUserCancelledError)
            self?.extensionContext?.cancelRequest(withError: error)
        }

        let host = UIHostingController(rootView: ShareSheetView(model: model))
        host.view.backgroundColor = .clear
        host.view.translatesAutoresizingMaskIntoConstraints = false
        addChild(host)
        view.addSubview(host.view)
        NSLayoutConstraint.activate([
            host.view.topAnchor.constraint(equalTo: view.topAnchor),
            host.view.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            host.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            host.view.trailingAnchor.constraint(equalTo: view.trailingAnchor),
        ])
        host.didMove(toParent: self)

        let context = extensionContext
        Task { [weak self] in
            await self?.model.load(from: context)
        }
    }
}
