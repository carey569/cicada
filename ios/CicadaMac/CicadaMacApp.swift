import AppKit
import CicadaDomain
import SwiftUI

@main
struct CicadaMacApp: App {
    @NSApplicationDelegateAdaptor(CicadaMacAppDelegate.self) private var appDelegate
    @State private var env = MacAppEnvironment.shared
    @Environment(\.openWindow) private var openWindow

    var body: some Scene {
        Window("Cicada", id: "main") {
            MainWindowView()
                .environment(env)
                .frame(minWidth: 920, minHeight: 620)
                .onAppear {
                    env.onActivateMainWindow = {
                        openWindow(id: "main")
                    }
                    env.onToggleQuickPanel = {
                        QuickCapturePanelController.shared.toggle()
                    }
                }
        }
        .defaultSize(width: 1120, height: 740)
        .commands {
            CommandMenu("导航") {
                Button("记") { env.selectedSection = .capture }
                    .keyboardShortcut("1", modifiers: .command)
                Button("问") { env.selectedSection = .chat }
                    .keyboardShortcut("2", modifiers: .command)
                Button("提醒") { env.selectedSection = .reminders }
                    .keyboardShortcut("3", modifiers: .command)
                Button("库") { env.selectedSection = .library }
                    .keyboardShortcut("4", modifiers: .command)
                Button("理解与进化") { env.selectedSection = .evolution }
                    .keyboardShortcut("5", modifiers: .command)
                Button("设置") { env.selectedSection = .settings }
                    .keyboardShortcut("6", modifiers: .command)
                Divider()
                Button("呼出悬浮随手记") {
                    QuickCapturePanelController.shared.toggle()
                }
                .keyboardShortcut("k", modifiers: [.command, .shift])
            }
        }

        MenuBarExtra("Cicada", systemImage: "leaf.circle.fill") {
            Button("随手记 / 快速问（\(env.hotkey.preset.shortBadge)）") {
                QuickCapturePanelController.shared.show()
            }
            Button("打开 Cicada 主窗口") {
                openWindow(id: "main")
                env.activateMainWindow()
            }
            Divider()
            if env.session.isSignedIn {
                if env.menuBarReminders.isEmpty {
                    Text("暂无待办提醒")
                } else {
                    Text("近期提醒")
                    ForEach(env.menuBarReminders) { item in
                        Button(
                            "\(item.title) · \(DisplayDate.shortDateTime(item.displayTime, in: env.session.timeZone))"
                        ) {
                            env.pendingReminderId = item.id
                            env.selectedSection = .reminders
                            openWindow(id: "main")
                            env.activateMainWindow()
                        }
                    }
                }
                Divider()
            }
            Button("退出 Cicada") {
                NSApplication.shared.terminate(nil)
            }
            .keyboardShortcut("q", modifiers: .command)
        }
    }
}

/// 应用生命周期代理：点击 Dock 图标时重新显示唯一主窗口，切回前台时刷新提醒与通知。
@MainActor
final class CicadaMacAppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            MacAppEnvironment.shared.activateMainWindow()
        }
        return false
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        let env = MacAppEnvironment.shared
        guard env.session.isSignedIn else { return }
        Task {
            await env.notifications.sync(askingPermission: false)
            await env.refreshMenuBarReminders()
        }
    }
}
