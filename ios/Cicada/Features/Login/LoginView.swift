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
            Form {
                Section {
                    VStack(spacing: 10) {
                        ZStack {
                            RoundedRectangle(cornerRadius: 18, style: .continuous)
                                .fill(AppTheme.brandFill.gradient)
                                .frame(width: 64, height: 64)
                                .shadow(color: AppTheme.brandFill.opacity(0.25), radius: 10, y: 4)
                            Image(systemName: "sparkles")
                                .font(.system(size: 28, weight: .medium))
                                .foregroundStyle(.white)
                        }
                        Text("Cicada")
                            .font(.title2.bold())
                        Text("随手记录、随时问答、到点提醒")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 12)
                    .listRowBackground(Color.clear)
                }

                if session.endReason == .expired {
                    Section {
                        Label("登录已失效，请重新登录", systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(.orange)
                    }
                }

                Section {
                    TextField("服务器地址", text: $server)
                        .keyboardType(.URL)
                        .textContentType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($focus, equals: .server)
                        .submitLabel(.next)
                        .onSubmit { focus = .password }
                    SecureField("登录密码", text: $password)
                        .textContentType(.password)
                        .focused($focus, equals: .password)
                        .submitLabel(.go)
                        .onSubmit(signIn)
                } footer: {
                    Text("用网页版 Cicada 的登录密码登录。这台手机会以「\(UIDevice.current.name)」出现在设备列表里，随时可以撤销。")
                }

                if let errorMessage {
                    Section {
                        Label(errorMessage, systemImage: "exclamationmark.circle.fill")
                            .font(.subheadline)
                            .foregroundStyle(.red)
                    }
                }

                Section {
                    Button(action: signIn) {
                        HStack(spacing: 8) {
                            Spacer()
                            if isSigningIn {
                                ProgressView()
                                    .tint(.white)
                            }
                            Text(isSigningIn ? "登录中…" : "登录")
                                .fontWeight(.semibold)
                            Spacer()
                        }
                        .padding(.vertical, 4)
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!canSubmit)
                    .listRowInsets(EdgeInsets())
                    .listRowBackground(Color.clear)
                }
            }
            .navigationBarTitleDisplayMode(.inline)
            .onAppear {
                if let last = session.lastServer, server == AppEnvironment.defaultServer { server = last }
                focus = .password
            }
        }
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
