import CicadaApplication
import SwiftUI

/// 「我」：账号、相册同步，以及后面要加的设备、用量、外观、数据、签名、版本。
struct SettingsRootView: View {
    @Environment(SessionStore.self) private var session
    @State private var sync = SyncViewModel(environment: .shared)
    @State private var confirmingSignOut = false
    @State private var isSigningOut = false

    var body: some View {
        NavigationStack {
            Form {
                accountSection
                syncSection
                // MARK: - 设备（待加：GET /devices，标出本机，可以撤销其它设备）
                // MARK: - 本月用量（待加：总费用、缓存命中率、语音时长和费用、模型状态）
                // MARK: - 外观（待加：跟随系统、浅色、深色）
                // MARK: - 数据（待加：本机待上传 N 条；导出）
                // MARK: - 签名（待加：签名到期时间，到期前一天提醒重装）
                // MARK: - 版本（待加）
            }
            .navigationTitle("我")
            .task { await sync.refresh() }
        }
    }

    // MARK: - 账号

    private var accountSection: some View {
        Section("账号") {
            if let credential = session.credential {
                LabeledContent("服务器", value: credential.server.host() ?? credential.server.absoluteString)
                LabeledContent("设备名", value: credential.deviceName)
            }
            Button(role: .destructive) {
                confirmingSignOut = true
            } label: {
                HStack {
                    Text("退出登录")
                    if isSigningOut {
                        Spacer()
                        ProgressView()
                    }
                }
            }
            .disabled(isSigningOut)
            .confirmationDialog("退出登录？", isPresented: $confirmingSignOut, titleVisibility: .visible) {
                Button("退出登录", role: .destructive) { signOut() }
            } message: {
                Text("相册同步会停止。这台手机会从网页「我」页的设备列表里移除，下次要重新输入密码登录。")
            }
        }
    }

    // MARK: - 相册同步

    private var syncSection: some View {
        Section {
            NavigationLink {
                SyncSettingsView(model: sync)
            } label: {
                LabeledContent("相册同步") {
                    if let snapshot = sync.snapshot {
                        Text(SyncViewModel.describe(snapshot.phase))
                    }
                }
            }
        } footer: {
            Text("相册里的图片在 Wi-Fi 下自动上传原图。")
        }
    }

    private func signOut() {
        isSigningOut = true
        Task {
            defer { isSigningOut = false }
            await session.signOut()
        }
    }
}
