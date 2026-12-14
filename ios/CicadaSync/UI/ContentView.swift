import CicadaSyncApplication
import CicadaSyncDomain
import SwiftUI

/// 唯一的页面：连接、开关、状态、现在同步、调试。
struct ContentView: View {
    @Bindable var model: SyncViewModel
    @State private var showingLogin = false

    var body: some View {
        NavigationStack {
            Form {
                connectionSection
                if model.snapshot?.credential != nil {
                    syncSection
                    statusSection
                    debugSection
                }
            }
            .navigationTitle("Cicada 同步")
            .sheet(isPresented: $showingLogin) {
                LoginView(model: model)
            }
            .alert(
                "提示",
                isPresented: Binding(get: { model.message != nil }, set: { if !$0 { model.message = nil } })
            ) {
                Button("好") { model.message = nil }
            } message: {
                Text(model.message ?? "")
            }
            .task { await model.keepRefreshing() }
        }
    }

    // MARK: - 连接

    @ViewBuilder
    private var connectionSection: some View {
        Section("连接") {
            if let credential = model.snapshot?.credential {
                LabeledContent("设备", value: credential.deviceName)
                LabeledContent("服务器", value: credential.server.host() ?? credential.server.absoluteString)
                if model.snapshot?.phase == .needsReauth {
                    Button("令牌已失效，重新登录") { showingLogin = true }
                }
                Button("退出登录", role: .destructive) {
                    Task { await model.signOut() }
                }
            } else {
                Text("登录后，相册里的图片会在 Wi-Fi 下自动上传原图到你的 Cicada。")
                    .foregroundStyle(.secondary)
                Button("登录") { showingLogin = true }
            }
        }
    }

    // MARK: - 开关

    private var syncSection: some View {
        Section {
            Toggle(
                "自动同步",
                isOn: Binding(
                    get: { model.snapshot?.enabled ?? false },
                    set: { enabled in Task { await model.setEnabled(enabled) } }
                )
            )
            Button {
                Task { await model.syncNow() }
            } label: {
                HStack {
                    Text("现在同步")
                    if model.isWorking {
                        Spacer()
                        ProgressView()
                    }
                }
            }
            .disabled(!(model.snapshot?.enabled ?? false) || model.isWorking)
            if model.snapshot?.phase == .noPhotoAccess {
                Button("允许访问相册") {
                    Task {
                        _ = await model.ensurePhotoAccess()
                        await model.refresh()
                    }
                }
            }
        } footer: {
            Text("只在 Wi-Fi 下导出和上传；个人热点和低数据模式下不传。点「现在同步」后切到后台也会继续，系统会显示进度。")
        }
    }

    // MARK: - 状态

    private var statusSection: some View {
        Section("状态") {
            if let snapshot = model.snapshot {
                LabeledContent("当前", value: SyncViewModel.describe(snapshot.phase))
                LabeledContent("已同步", value: "\(snapshot.done) / 共 \(snapshot.total) 张")
                if snapshot.remaining > 0 {
                    LabeledContent("还剩", value: "\(snapshot.remaining) 张（上传中 \(snapshot.uploading)）")
                }
                LabeledContent("最近同步", value: snapshot.lastSuccessAt.map(Self.format) ?? "还没有")
                if snapshot.failed + snapshot.skipped > 0 {
                    NavigationLink {
                        ProblemsView(model: model)
                    } label: {
                        LabeledContent("没传上的", value: "失败 \(snapshot.failed) · 跳过 \(snapshot.skipped)")
                    }
                }
            } else {
                ProgressView()
            }
        }
    }

    // MARK: - 调试

    private var debugSection: some View {
        Section {
            Toggle(
                "只同步最近 20 张",
                isOn: Binding(
                    get: { model.snapshot?.recentOnly ?? false },
                    set: { value in Task { await model.setRecentOnly(value) } }
                )
            )
        } header: {
            Text("调试")
        } footer: {
            Text("第一次在真机上试用时打开，确认没问题后再关掉，开始同步全部照片。")
        }
    }

    private static func format(_ date: Date) -> String {
        date.formatted(.dateTime.month().day().hour().minute())
    }
}

/// 登录：服务器地址、密码、设备名。
struct LoginView: View {
    @Bindable var model: SyncViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var server = AppEnvironment.defaultServer
    @State private var password = ""
    @State private var deviceName = UIDevice.current.name

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("服务器地址", text: $server)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("登录密码", text: $password)
                    TextField("设备名", text: $deviceName)
                } footer: {
                    Text("用网页版 Cicada 的登录密码换一个只能上传照片的设备令牌，可以在网页「我」页里撤销。")
                }
            }
            .navigationTitle("登录")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("登录") {
                        Task {
                            if await model.signIn(server: server, password: password, deviceName: deviceName) {
                                dismiss()
                            }
                        }
                    }
                    .disabled(password.isEmpty || deviceName.isEmpty || model.isWorking)
                }
            }
        }
    }
}

/// 失败和跳过的照片，以及原因。
struct ProblemsView: View {
    @Bindable var model: SyncViewModel

    var body: some View {
        List {
            if model.problems.contains(where: { $0.status == .failed }) {
                Section {
                    Button("重试失败的照片") {
                        Task { await model.retryFailed() }
                    }
                }
            }
            Section {
                ForEach(model.problems, id: \.key) { item in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(item.status == .failed ? "失败" : "跳过")
                            .font(.headline)
                        Text(item.lastError ?? "没有记录原因")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                        if let createdAt = item.createdAt {
                            Text("拍摄于 \(createdAt.formatted(date: .abbreviated, time: .shortened))")
                                .font(.caption)
                                .foregroundStyle(.tertiary)
                        }
                    }
                }
            }
        }
        .navigationTitle("没传上的照片")
        .task { await model.loadProblems() }
    }
}
