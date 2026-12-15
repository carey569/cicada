import CicadaApplication
import Foundation

/// 「库」的生命周期钩子：启动时、退出登录时清掉下载到本机的原文件（录音、原图、PDF 等）。
@MainActor
final class LibraryFeature: AppFeature {
    static let shared = LibraryFeature()

    private init() {}

    func didFinishLaunching() {
        LibraryFileStore.shared.removeAll()
    }

    func sessionDidEnd(_ reason: SessionEndReason) async {
        LibraryFileStore.shared.removeAll()
    }
}
