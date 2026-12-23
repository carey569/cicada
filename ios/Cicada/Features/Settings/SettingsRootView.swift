import CicadaApplication
import SwiftUI

/// 「我」：账号、相册同步、设备、本月用量、外观、数据、签名、版本。
struct SettingsRootView: View {
    @Environment(SessionStore.self) private var session
    @Environment(\.timeZone) private var timeZone
    @State private var sync = SyncViewModel(environment: .shared)
    @State private var devices = DevicesModel(gateway: AppEnvironment.shared.devices)
    @State private var usage = UsageModel(gateway: AppEnvironment.shared.usage)
    @State private var export = ExportModel(exporter: SettingsFeature.shared.exporter)
    @State private var confirmingSignOut = false
    @State private var isSigningOut = false
    @State private var showingExport = false
    @State private var toast: String?

    var body: some View {
        NavigationStack {
            Form {
                accountSection
                ReminderNotificationSection(notifications: RemindersFeature.shared.notifications) { message in
                    toast = message
                }
                syncSection
                DevicesSection(model: devices)
                UsageSection(model: usage)
                AppearanceSection()
                dataSection
                SigningSection(reminder: SettingsFeature.shared.signing)
                versionSection
            }
            .navigationTitle("我")
            .task { await refresh() }
            .refreshable { await refresh() }
            .errorAlert($devices.message)
            .libraryToast($toast)
            .sheet(isPresented: $showingExport, onDismiss: { export.reset() }) {
                ExportSheet(model: export)
            }
        }
    }

    /// 刷新相册同步状态、设备列表和用量（同时进行）。
    private func refresh() async {
        let sync = sync
        let devices = devices
        let usage = usage
        let timeZone = timeZone
        await withDiscardingTaskGroup { group in
            group.addTask { await sync.refresh() }
            group.addTask { await devices.load() }
            group.addTask { await usage.load(in: timeZone) }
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

    // MARK: - 数据

    private var dataSection: some View {
        Section {
            LabeledContent("本机待上传", value: "\(CaptureFeature.shared.pendingCount) 条")
            Button("导出全部数据") { showingExport = true }
        } header: {
            Text("数据")
        } footer: {
            Text("全部记录、对话、提醒和原文件打成一个 zip 压缩包，下载后可以存到「文件」。")
        }
    }

    // MARK: - 版本

    private var versionSection: some View {
        Section {
            LabeledContent("版本", value: Self.version)
        }
    }

    /// `0.1.0 (1)`：`CFBundleShortVersionString`（`CFBundleVersion`）。
    private static var version: String {
        let info = Bundle.main.infoDictionary
        let short = info?["CFBundleShortVersionString"] as? String ?? "?"
        let build = info?["CFBundleVersion"] as? String ?? "?"
        return "\(short) (\(build))"
    }

    private func signOut() {
        isSigningOut = true
        Task {
            defer { isSigningOut = false }
            await session.signOut()
        }
    }
}
