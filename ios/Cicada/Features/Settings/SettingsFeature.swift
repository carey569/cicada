import CicadaApplication
import Foundation

/// 「我」的生命周期钩子和服务（占位：签名到期提醒等由「我」的实现替换这个文件）。
@MainActor
final class SettingsFeature: AppFeature {
    static let shared = SettingsFeature()

    private init() {}
}
