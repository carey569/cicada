import SwiftUI
import UIKit

/// App 入口。
@main
struct CicadaApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(AppEnvironment.shared.session)
        }
        .onChange(of: scenePhase) { _, phase in
            guard phase == .active else { return }
            AppEnvironment.shared.didBecomeActive()
        }
    }
}

/// 处理启动、后台任务登记和系统后台上传的唤起。
final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        let environment = AppEnvironment.shared
        // 后台任务的处理函数必须在启动结束前登记（各功能的在 start() 里通过 AppFeature.didFinishLaunching 登记）。
        environment.background.register()
        environment.start()
        return true
    }

    func application(
        _ application: UIApplication,
        handleEventsForBackgroundURLSession identifier: String,
        completionHandler: @escaping () -> Void
    ) {
        // 同步上传的会话在 AppEnvironment.shared 里已经重建，其它的交给认领它的功能。
        AppEnvironment.shared.handleBackgroundURLSessionEvents(identifier: identifier, completion: completionHandler)
    }
}
