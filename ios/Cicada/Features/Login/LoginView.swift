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
                if session.endReason == .expired {
                    Section {
                        Label("登录已失效，请重新登录", systemImage: "exclamationmark.triangle")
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
                    Text("用网页版 Cicada 的登录密码登录。这台手机会以「\(UIDevice.current.name)」出现在网页「我」页的设备列表里，可以随时撤销。")
                }
                if let errorMessage {
                    Section {
                        Text(errorMessage)
                            .foregroundStyle(.red)
                    }
                }
                Section {
                    Button(action: signIn) {
                        HStack {
                            Text("登录")
                            if isSigningIn {
                                Spacer()
                                ProgressView()
                            }
                        }
                    }
                    .disabled(!canSubmit)
                }
            }
            .navigationTitle("登录 Cicada")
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
