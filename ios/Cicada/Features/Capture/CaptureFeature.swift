import CicadaApplication
import Foundation

/// 「记」的生命周期钩子和服务（占位：离线队列、后台上传等由「记」的实现替换这个文件）。
///
/// 需要的话实现 ``AppFeature`` 的方法：启动时登记后台任务、登录后开始上传、退出时暂停、
/// 接管自己后台 `URLSession` 的系统唤起。
@MainActor
final class CaptureFeature: AppFeature {
    static let shared = CaptureFeature()

    private init() {}
}
