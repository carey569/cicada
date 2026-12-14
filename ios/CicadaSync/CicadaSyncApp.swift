import SwiftUI
import UIKit

/// App 入口。
@main
struct CicadaSyncApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @Environment(\.scenePhase) private var scenePhase
    @State private var model = SyncViewModel(environment: .shared)

    var body: some Scene {
        WindowGroup {
            ContentView(model: model)
        }
        .onChange(of: scenePhase) { _, phase in
            guard phase == .active else { return }
            Task {
                await AppEnvironment.shared.foregroundSync()
                await model.refresh()
            }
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
        // 后台任务的处理函数必须在启动结束前登记。
        environment.background.register()
        environment.start()
        return true
    }

    func application(
        _ application: UIApplication,
        handleEventsForBackgroundURLSession identifier: String,
        completionHandler: @escaping () -> Void
    ) {
        // AppEnvironment.shared 已经重建了同一个标识符的后台会话，结果会从它的代理回来。
        AppEnvironment.shared.setBackgroundEventsCompletion(completionHandler)
    }
}
