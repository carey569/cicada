import CicadaAdapters
import SwiftUI
import UIKit

/// 登录页：服务器地址和网页版的登录密码，换一个设备令牌。设备名用手机名。
struct LoginView: View {
    private enum Field {
        case server, password
    }

    @Environment(SessionStore.self) private var session
    @State private var server: String
    @State private var password = ""
    @State private var isSigningIn = false
    @State private var errorMessage: String?
    @FocusState private var focus: Field?

    init(server: String = AppEnvironment.defaultServer) {
        _server = State(initialValue: server)
    }

    var body: some View {
        NavigationStack {
            ZStack {
                AppAmbientBackground()

                ScrollView {
                    GlassEffectContainer(spacing: 16) {
                        VStack(spacing: 22) {
                            brandHeader
                                .padding(.top, 44)

                            if session.endReason == .expired {
                                Label("登录已失效，请重新登录", systemImage: "exclamationmark.triangle.fill")
                                    .font(.subheadline)
                                    .foregroundStyle(.orange)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .padding(.horizontal, 16)
                                    .padding(.vertical, 12)
                                    .glassEffect(
                                        .regular.tint(.orange.opacity(0.16)),
                                        in: .rect(cornerRadius: 18, style: .continuous)
                                    )
                            }

                            VStack(spacing: 0) {
                                HStack(spacing: 12) {
                                    Image(systemName: "globe")
                                        .foregroundStyle(.secondary)
                                        .frame(width: 20)
                                    TextField("服务器地址", text: $server)
                                        .keyboardType(.URL)
                                        .textContentType(.URL)
                                        .textInputAutocapitalization(.never)
                                        .autocorrectionDisabled()
                                        .focused($focus, equals: .server)
                                        .submitLabel(.next)
                                        .onSubmit { focus = .password }
                                }
                                .padding(.horizontal, 16)
                                .padding(.vertical, 14)

                                Divider()
                                    .padding(.leading, 48)
                                    .opacity(0.5)

                                HStack(spacing: 12) {
                                    Image(systemName: "key.fill")
                                        .foregroundStyle(.secondary)
                                        .frame(width: 20)
                                    SecureField("登录密码", text: $password)
                                        .textContentType(.password)
                                        .focused($focus, equals: .password)
                                        .submitLabel(.go)
                                        .onSubmit(signIn)
                                }
                                .padding(.horizontal, 16)
                                .padding(.vertical, 14)
                            }
                            .glassEffect(.regular, in: .rect(cornerRadius: 24, style: .continuous))

                            if let errorMessage {
                                Label(errorMessage, systemImage: "exclamationmark.circle.fill")
                                    .font(.subheadline)
                                    .foregroundStyle(.red)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .padding(.horizontal, 16)
                                    .padding(.vertical, 12)
                                    .glassEffect(
                                        .regular.tint(.red.opacity(0.14)),
                                        in: .rect(cornerRadius: 18, style: .continuous)
                                    )
                            }

                            Button(action: signIn) {
                                HStack(spacing: 8) {
                                    Spacer()
                                    if isSigningIn {
                                        ProgressView()
                                            .tint(.white)
                                    }
                                    Text(isSigningIn ? "登录中…" : "登录")
                                        .font(.headline)
                                    Spacer()
                                }
                                .padding(.vertical, 8)
                            }
                            .buttonStyle(.glassProminent)
                            .tint(AppTheme.accent)
                            .controlSize(.large)
                            .disabled(!canSubmit)

                            Text("用网页版 Cicada 的登录密码登录。这台手机会以「\(UIDevice.current.name)」出现在设备列表里，随时可以撤销。")
                                .font(.footnote)
                                .foregroundStyle(.secondary)
                                .multilineTextAlignment(.center)
                                .padding(.horizontal, 8)
                        }
                        .padding(.horizontal, 22)
                        .padding(.bottom, 32)
                    }
                }
                .scrollDismissesKeyboard(.interactively)
            }
            .navigationBarTitleDisplayMode(.inline)
            .onAppear {
                if let last = session.lastServer, server == AppEnvironment.defaultServer { server = last }
                focus = .password
            }
        }
    }

    private var brandHeader: some View {
        VStack(spacing: 12) {
            ZStack {
                RoundedRectangle(cornerRadius: 22, style: .continuous)
                    .fill(AppTheme.brandFill.gradient)
                    .frame(width: 72, height: 72)
                Image(systemName: "sparkles")
                    .font(.system(size: 30, weight: .medium))
                    .foregroundStyle(.white)
            }
            .glassEffect(
                .regular.tint(AppTheme.brandFill.opacity(0.35)), in: .rect(cornerRadius: 22, style: .continuous)
            )
            .shadow(color: AppTheme.brandFill.opacity(0.28), radius: 14, y: 6)

            Text("Cicada")
                .font(.title.bold())
            Text("随手记录、随时问答、到点提醒")
                .font(.subheadline)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
    }

    private var canSubmit: Bool {
        !isSigningIn && !password.isEmpty && !server.trimmingCharacters(in: .whitespaces).isEmpty
    }

    private func signIn() {
        guard canSubmit else { return }
        isSigningIn = true
        errorMessage = nil
        Task {
            defer { isSigningIn = false }
            do {
                try await session.signIn(server: server, password: password)
            } catch {
                errorMessage = ErrorMessages.message(for: error)
                password = ""
                focus = .password
            }
        }
    }
}
