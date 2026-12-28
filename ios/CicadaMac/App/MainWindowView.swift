import SwiftUI

/// macOS 主窗口根视图：未登录展示登录卡片，登录后展示原生 `NavigationSplitView` 宽屏侧边栏。
struct MainWindowView: View {
    @Environment(MacAppEnvironment.self) private var env

    var body: some View {
        Group {
            switch env.session.state {
            case .loading:
                VStack(spacing: 12) {
                    ProgressView()
                    Text("正在启动 Cicada…")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            case .signedOut:
                MacLoginView()
            case .signedIn:
                signedInSplitView
            }
        }
        .preferredColorScheme(env.appearance.colorScheme)
        .tint(MacTheme.accent)
        .task {
            await env.bootstrap()
        }
    }

    private var signedInSplitView: some View {
        @Bindable var bindableEnv = env
        return NavigationSplitView {
            List(MacSection.allCases, selection: $bindableEnv.selectedSection) { section in
                HStack(spacing: 10) {
                    Image(systemName: section.systemImage)
                        .frame(width: 18)
                        .foregroundStyle(env.selectedSection == section ? MacTheme.accent : .secondary)
                    Text(section.title)
                    Spacer()
                    if section == .reminders && env.attentionReminderCount > 0 {
                        Text("\(env.attentionReminderCount)")
                            .font(.caption2.monospacedDigit().weight(.semibold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .glassEffect(.regular.tint(.orange), in: .capsule)
                    }
                }
                .tag(section)
            }
            .listStyle(.sidebar)
            .navigationSplitViewColumnWidth(min: 170, ideal: 195, max: 230)
            .safeAreaInset(edge: .bottom) {
                GlassEffectContainer {
                    Button {
                        QuickCapturePanelController.shared.show()
                    } label: {
                        HStack {
                            Label("随手记", systemImage: "bolt.fill")
                                .font(.caption.weight(.semibold))
                            Spacer()
                            Text(env.hotkey.preset.shortBadge)
                                .font(.caption2.monospaced())
                                .foregroundStyle(.secondary)
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .glassEffect(
                            .regular.tint(MacTheme.accent.opacity(0.18)).interactive(),
                            in: .capsule
                        )
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(MacTheme.accent)
                    .padding(.horizontal, 12)
                    .padding(.bottom, 12)
                }
            }
        } detail: {
            Group {
                switch env.selectedSection {
                case .capture: MacCaptureView()
                case .chat: MacChatView()
                case .reminders: MacRemindersView()
                case .library: MacLibraryView()
                case .evolution: MacEvolutionView()
                case .settings: MacSettingsView()
                }
            }
            .navigationTitle(env.selectedSection.title)
        }
    }
}
