import CicadaAdapters
import CicadaApplication
import Foundation

/// 「我」的生命周期钩子和服务：签名到期提醒、数据导出。
@MainActor
final class SettingsFeature: AppFeature {
    static let shared = SettingsFeature()

    /// 签名到期提醒（到期时间从 App 包里的描述文件读）。
    let signing: SigningReminder
    /// 数据导出。
    let exporter: any DataExporter

    private init() {
        signing = SigningReminder(expiry: ProvisioningProfile.load(from: .main)?.expiry)
        exporter = HTTPDataExporter(client: AppEnvironment.shared.api)
    }

    /// 每次回到前台（含启动）重排签名到期提醒：重新安装后到期时间变了。没登录时不问通知权限。
    func didBecomeActive() async {
        let session = AppEnvironment.shared.session
        await signing.reschedule(timeZone: session.timeZone, askingPermission: session.isSignedIn)
    }

    /// 登录后（含启动时恢复登录）重排签名到期提醒，第一次时在这里问通知权限。
    func sessionDidStart(_ credential: Credential) async {
        await signing.reschedule(timeZone: AppEnvironment.shared.session.timeZone, askingPermission: true)
    }

    /// 退出登录：删掉导出的文件。签名提醒和账号无关，留着。
    func sessionDidEnd(_ reason: SessionEndReason) async {
        ExportModel.removeFiles()
    }
}
