import CicadaApplication
import Foundation

/// 一个功能（记、库、我……）要在 App 生命周期里做的事。
///
/// 每个功能在自己目录下有一个 `XxxFeature.swift`（`final class XxxFeature: AppFeature`，`static let shared`），
/// 由 ``AppEnvironment/features`` 统一调用；只实现用得到的方法，其它用默认的空实现。
/// 功能自己的服务（离线队列、下载器等）放在功能目录里，用 `extension AppEnvironment` 加静态属性，
/// 或者放在 `XxxFeature` 里，不用改组合根。
///
/// `XxxFeature.shared` 在 ``AppEnvironment/shared`` 创建好之后才第一次被访问，可以放心使用 `AppEnvironment.shared`。
@MainActor
protocol AppFeature: AnyObject {
    /// 启动时调用一次（`application(_:didFinishLaunchingWithOptions:)` 里）。后台任务的登记必须在这里做。
    func didFinishLaunching()

    /// 每次回到前台。
    func didBecomeActive() async

    /// 登录成功，或启动时从钥匙串恢复了登录。可以开始上传等需要登录的工作。
    func sessionDidStart(_ credential: Credential) async

    /// 退出登录，或令牌失效（任何请求得到 401）。界面已经回到登录页；暂停需要登录的工作、清掉缓存。
    func sessionDidEnd(_ reason: SessionEndReason) async

    /// 系统在后台唤起 App，交回某个后台 `URLSession` 的结果。
    ///
    /// 是这个功能的会话时：重建同一个标识符的会话，留下 `completion`，等会话的
    /// `urlSessionDidFinishEvents(forBackgroundURLSession:)` 之后在主线程调用它，返回 true；不是时返回 false。
    func handleBackgroundURLSessionEvents(identifier: String, completion: @escaping () -> Void) -> Bool
}

extension AppFeature {
    func didFinishLaunching() {}
    func didBecomeActive() async {}
    func sessionDidStart(_ credential: Credential) async {}
    func sessionDidEnd(_ reason: SessionEndReason) async {}
    func handleBackgroundURLSessionEvents(identifier: String, completion: @escaping () -> Void) -> Bool { false }
}
