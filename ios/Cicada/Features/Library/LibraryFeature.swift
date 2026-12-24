import CicadaApplication
import Foundation

/// 「库」的生命周期钩子：持有列表状态（切换侧边抽屉时保留筛选和结果），启动和退出时清掉本机临时文件。
@MainActor
final class LibraryFeature: AppFeature {
    static let shared = LibraryFeature()

    /// 列表状态（跨分区切换不丢失搜索和筛选）。
    private(set) var list = LibraryListModel()

    private init() {}

    func didFinishLaunching() {
        LibraryFileStore.shared.removeAll()
    }

    func sessionDidEnd(_ reason: SessionEndReason) async {
        LibraryFileStore.shared.removeAll()
        list = LibraryListModel()
    }
}
