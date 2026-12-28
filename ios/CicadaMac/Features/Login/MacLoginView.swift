import AppKit
import SwiftUI

/// macOS 端登录页面。
struct MacLoginView: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var server: String = ""
    @State private var password: String = ""
    @State private var deviceName: String = Host.current().localizedName ?? "Mac"
    @State private var isSubmitting = false
    @State private var errorMessage: String?

    var body: some View {
        ZStack {
            MacAmbientBackground()

            GlassEffectContainer(spacing: 18) {
                VStack(spacing: 22) {
                    VStack(spacing: 10) {
                        if let icon = NSApplication.shared.applicationIconImage {
                            Image(nsImage: icon)
                                .resizable()
                                .frame(width: 72, height: 72)
                                .shadow(color: MacTheme.brandFill.opacity(0.25), radius: 12, y: 5)
                        }
                        Text("Cicada")
                            .font(.largeTitle.weight(.bold))
                        Text("个人第二大脑 · macOS 桌面端")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }

                    if case .signedOut(let notice) = env.session.state, let notice {
                        Label(notice, systemImage: "info.circle")
                            .font(.caption)
                            .foregroundStyle(.orange)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 6)
                            .glassEffect(.regular.tint(.orange.opacity(0.14)), in: .capsule)
                    }

                    VStack(alignment: .leading, spacing: 14) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("服务器地址").font(.caption).foregroundStyle(.secondary)
                            TextField("https://cicada.agentai.ac.cn", text: $server)
                                .textFieldStyle(.roundedBorder)
                        }

                        VStack(alignment: .leading, spacing: 4) {
                            Text("登录密码").font(.caption).foregroundStyle(.secondary)
                            SecureField("输入网页版登录密码", text: $password)
                                .textFieldStyle(.roundedBorder)
                                .onSubmit { Task { await submit() } }
                        }

                        VStack(alignment: .leading, spacing: 4) {
                            Text("设备名称").font(.caption).foregroundStyle(.secondary)
                            TextField("这台 Mac 的名称", text: $deviceName)
                                .textFieldStyle(.roundedBorder)
                        }

                        if let errorMessage {
                            Text(errorMessage)
                                .font(.caption)
                                .foregroundStyle(.red)
                        }

                        Button {
                            Task { await submit() }
                        } label: {
                            HStack {
                                Spacer()
                                if isSubmitting {
                                    ProgressView().controlSize(.small)
                                } else {
                                    Text("登录")
                                        .font(.headline)
                                }
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .buttonStyle(.glassProminent)
                        .tint(MacTheme.accent)
                        .controlSize(.large)
                        .disabled(
                            isSubmitting || server.trimmingCharacters(in: .whitespaces).isEmpty || password.isEmpty
                        )
                        .padding(.top, 6)
                    }
                    .padding(24)
                    .frame(width: 390)
                    .glassEffect(.regular, in: .rect(cornerRadius: 24, style: .continuous))
                }
                .padding(40)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .onAppear {
            if server.isEmpty {
                server = env.session.lastServer
            }
        }
    }

    private func submit() async {
        guard !isSubmitting else { return }
        isSubmitting = true
        errorMessage = nil
        defer { isSubmitting = false }
        do {
            try await env.session.signIn(server: server, password: password, deviceName: deviceName)
            password = ""
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }
}
