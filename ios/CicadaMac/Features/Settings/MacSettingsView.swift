import AppKit
import CicadaApplication
import CicadaDomain
import SwiftUI

/// 「设置」桌面端视图：外观、全局快捷键、macOS 本地通知与测试、已登录设备、本月用量、数据导出与退出登录。
struct MacSettingsView: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var devices: [Device] = []
    @State private var usage: UsageStats?
    @State private var isLoading = false
    @State private var testNoticeMessage: String?
    @State private var isExportSheetOpen = false
    @State private var exportPassword = ""
    @State private var isExporting = false
    @State private var exportResultMessage: String?

    var body: some View {
        @Bindable var bindableEnv = env
        Form {
            Section("桌面体验") {
                Picker("外观", selection: $bindableEnv.appearance) {
                    ForEach(MacAppearance.allCases) { item in
                        Text(item.label).tag(item)
                    }
                }
                .pickerStyle(.segmented)

                Picker(
                    "全局快速呼出快捷键",
                    selection: Binding(
                        get: { env.hotkey.preset },
                        set: { env.hotkey.setPreset($0) }
                    )
                ) {
                    ForEach(GlobalHotkeyPreset.allCases) { preset in
                        Text(preset.label).tag(preset)
                    }
                }

                if env.hotkey.registrationFailed {
                    Text("当前快捷键可能已被其它应用占用，请切换另一个组合。")
                        .font(.caption)
                        .foregroundStyle(.orange)
                } else if env.hotkey.preset != .disabled {
                    Text("在任意应用里按下 \(env.hotkey.preset.shortBadge) 即可呼出悬浮「随手记 / 快速问」面板。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }

            Section("macOS 本地提醒通知") {
                Toggle(
                    "在这台 Mac 上弹出到点提醒通知",
                    isOn: Binding(
                        get: { env.notifications.isEnabled },
                        set: { env.notifications.setEnabled($0) }
                    )
                )

                HStack {
                    Text("已排程本地通知：\(env.notifications.scheduledCount) 条")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button("立即同步") {
                        Task { await env.notifications.sync(askingPermission: true) }
                    }
                    .controlSize(.small)

                    Button(env.notifications.isSendingTest ? "发送中…" : "发送测试通知") {
                        Task {
                            let err = await env.notifications.sendTestNotification()
                            testNoticeMessage = err ?? "已发送，1 秒后将在右上角弹出测试通知"
                        }
                    }
                    .controlSize(.small)
                    .disabled(env.notifications.isSendingTest)
                }

                if env.notifications.notificationsDenied {
                    Text("系统通知权限已关闭，请前往「系统设置 › 通知 › Cicada」开启。")
                        .font(.caption)
                        .foregroundStyle(.orange)
                }
                if let testNoticeMessage {
                    Text(testNoticeMessage)
                        .font(.caption)
                        .foregroundStyle(MacTheme.accent)
                }
            }

            Section("本月模型用量") {
                if let usage {
                    HStack {
                        LabeledContent("统计月份", value: usage.monthLabel)
                        Spacer()
                        LabeledContent("本月合计", value: usage.totalCostText)
                    }
                    if let hit = usage.cacheHitText {
                        LabeledContent("缓存命中率", value: hit)
                    }
                    if let speech = usage.speech {
                        LabeledContent("语音转写", value: speech.text)
                    }
                    ForEach(usage.modelStatus, id: \.role) { status in
                        HStack {
                            Text(status.role)
                                .font(.caption.monospaced())
                                .frame(width: 80, alignment: .leading)
                            Text(status.modelName)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Spacer()
                            Image(systemName: status.isOK ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                                .foregroundStyle(status.isOK ? MacTheme.accent : .orange)
                        }
                    }
                } else if isLoading {
                    ProgressView().controlSize(.small)
                } else {
                    Text("暂无用量数据").font(.caption).foregroundStyle(.secondary)
                }
            }

            Section("已登录设备（\(devices.count)）") {
                ForEach(devices) { device in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text(device.name).font(.body.weight(.medium))
                                if device.isCurrent {
                                    Text("本机")
                                        .font(.caption2)
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 1)
                                        .background(MacTheme.accent.opacity(0.15), in: Capsule())
                                        .foregroundStyle(MacTheme.accent)
                                }
                            }
                            Text(
                                "\(device.scope.label) · 登录于 \(DisplayDate.date(device.createdAt, in: env.session.timeZone))"
                            )
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        }
                        Spacer()
                        if !device.isCurrent {
                            Button("撤销", role: .destructive) {
                                Task {
                                    try? await env.devices.revoke(deviceId: device.id)
                                    await loadData()
                                }
                            }
                            .controlSize(.small)
                        }
                    }
                }
            }

            Section("数据与账号") {
                if let server = env.session.credential?.server.absoluteString {
                    LabeledContent("服务器", value: server)
                }
                LabeledContent("用户时区", value: env.session.timeZone.identifier)

                HStack {
                    Button("导出全部数据（ZIP）") {
                        exportPassword = ""
                        exportResultMessage = nil
                        isExportSheetOpen = true
                    }
                    Spacer()
                    Button("退出登录", role: .destructive) {
                        Task { await env.session.signOut() }
                    }
                }

                if let exportResultMessage {
                    Text(exportResultMessage)
                        .font(.caption)
                        .foregroundStyle(MacTheme.accent)
                }
            }
        }
        .formStyle(.grouped)
        .task { await loadData() }
        .sheet(isPresented: $isExportSheetOpen) {
            VStack(alignment: .leading, spacing: 12) {
                Text("导出全部个人数据").font(.headline)
                Text("为保护隐私，导出前请再次输入登录密码。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                SecureField("登录密码", text: $exportPassword)
                    .textFieldStyle(.roundedBorder)
                HStack {
                    Spacer()
                    Button("取消") { isExportSheetOpen = false }
                    Button(isExporting ? "导出中…" : "开始导出") {
                        Task { await runExport() }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(MacTheme.accent)
                    .disabled(isExporting || exportPassword.isEmpty)
                }
            }
            .padding(20)
            .frame(width: 380)
        }
    }

    private func loadData() async {
        guard env.session.isSignedIn else { return }
        isLoading = true
        defer { isLoading = false }
        async let devs = try? env.devices.devices()
        async let stats = try? env.usageStats.usageStats(month: nil)
        devices = await devs ?? []
        usage = await stats
    }

    private func runExport() async {
        isExporting = true
        defer { isExporting = false }
        do {
            let downloads =
                FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
                ?? FileManager.default.temporaryDirectory
            let archive = try await env.dataExporter.export(password: exportPassword, into: downloads) { _ in }
            isExportSheetOpen = false
            exportResultMessage = "已导出到下载目录：\(archive.fileName)（\(ByteCountText.format(archive.byteCount))）"
            NSWorkspace.shared.activateFileViewerSelecting([archive.url])
        } catch {
            exportResultMessage = "导出失败：\(MacErrorText.message(for: error))"
        }
    }
}
