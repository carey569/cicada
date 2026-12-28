import AppKit
import CicadaApplication
import CicadaDomain
import SwiftUI
import UniformTypeIdentifiers

/// 悬浮快速「随手记 / 快速问」面板控制器（全局快捷键 `⌥Space` 或菜单栏触发，任意桌面空间置顶弹出）。
@MainActor
final class QuickCapturePanelController {
    static let shared = QuickCapturePanelController()

    private var panel: NSPanel?

    func toggle() {
        if let panel, panel.isVisible {
            hide()
        } else {
            show()
        }
    }

    func show() {
        let target = ensurePanel()
        if let screen = NSScreen.main {
            let frame = screen.visibleFrame
            let width: CGFloat = 560
            let height: CGFloat = 290
            let x = frame.midX - width / 2
            let y = frame.maxY - height - frame.height * 0.18
            target.setFrame(NSRect(x: x, y: y, width: width, height: height), display: true)
        }
        NSApplication.shared.activate(ignoringOtherApps: true)
        target.makeKeyAndOrderFront(nil)
    }

    func hide() {
        panel?.orderOut(nil)
    }

    private func ensurePanel() -> NSPanel {
        if let panel { return panel }
        let newPanel = QuickPanel(
            contentRect: NSRect(x: 0, y: 0, width: 560, height: 290),
            styleMask: [.titled, .closable, .fullSizeContentView, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        newPanel.titleVisibility = .hidden
        newPanel.titlebarAppearsTransparent = true
        newPanel.isFloatingPanel = true
        newPanel.level = .floating
        newPanel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        newPanel.isMovableByWindowBackground = true
        newPanel.backgroundColor = .clear
        newPanel.isOpaque = false
        newPanel.hasShadow = true

        let rootView = QuickCapturePanelView(onClose: { [weak self] in
            self?.hide()
        })
        .environment(MacAppEnvironment.shared)

        newPanel.contentView = NSHostingView(rootView: rootView)
        panel = newPanel
        return newPanel
    }
}

private final class QuickPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

private struct QuickCapturePanelView: View {
    enum QuickMode: String, CaseIterable, Identifiable {
        case capture
        case ask

        var id: String { rawValue }
        var label: String {
            switch self {
            case .capture: "随手记"
            case .ask: "快速问"
            }
        }
    }

    @Environment(MacAppEnvironment.self) private var env
    let onClose: () -> Void

    @State private var mode: QuickMode = .capture
    @State private var text: String = ""
    @State private var attachments: [MacStagedAttachment] = []
    @State private var isSubmitting = false
    @State private var feedback: String?
    @State private var isDropTargeted = false

    var body: some View {
        GlassEffectContainer(spacing: 12) {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    MacIconBadge(
                        systemName: mode == .capture ? "square.and.pencil" : "sparkles",
                        color: MacTheme.accent,
                        size: 26,
                        cornerRadius: 7
                    )
                    Picker("", selection: $mode) {
                        ForEach(QuickMode.allCases) { item in
                            Text(item.label).tag(item)
                        }
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 170)

                    Spacer()

                    Text("Esc 关闭 · ⌘↩ 发送")
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                }

                if !env.session.isSignedIn {
                    VStack(spacing: 10) {
                        Text("请先在 Cicada 主窗口登录账号")
                            .foregroundStyle(.secondary)
                        Button("打开主窗口登录") {
                            onClose()
                            env.activateMainWindow()
                        }
                        .buttonStyle(.glassProminent)
                        .tint(MacTheme.accent)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    ZStack(alignment: .topLeading) {
                        if text.isEmpty {
                            Text(
                                mode == .capture
                                    ? "记下一句话、链接，或拖入文件 / ⌘⇧V 粘贴截图…"
                                    : "输入问题，立刻在主窗口向 Cicada 提问…"
                            )
                            .font(.body)
                            .foregroundStyle(.tertiary)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 6)
                            .allowsHitTesting(false)
                        }
                        TextEditor(text: $text)
                            .font(.body)
                            .scrollContentBackground(.hidden)
                            .frame(minHeight: 110, maxHeight: 150)
                            .onKeyPress(keys: [.return]) { press in
                                if press.modifiers.contains(.command) {
                                    Task { await submit() }
                                    return .handled
                                }
                                return .ignored
                            }
                    }
                    .padding(8)
                    .background(
                        Color(nsColor: .textBackgroundColor).opacity(0.45),
                        in: .rect(cornerRadius: 14, style: .continuous)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 14, style: .continuous)
                            .strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.6)
                    )

                    if mode == .capture && !attachments.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                ForEach(attachments) { item in
                                    HStack(spacing: 6) {
                                        Image(systemName: item.isImage ? "photo" : "doc")
                                            .foregroundStyle(MacTheme.accent)
                                        Text(item.fileName)
                                            .font(.caption)
                                            .lineLimit(1)
                                            .frame(maxWidth: 140, alignment: .leading)
                                        Button {
                                            removeAttachment(id: item.id)
                                        } label: {
                                            Image(systemName: "xmark.circle.fill")
                                                .foregroundStyle(.secondary)
                                        }
                                        .buttonStyle(.plain)
                                    }
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 5)
                                    .glassEffect(.regular.interactive(), in: .capsule)
                                }
                            }
                        }
                    }

                    HStack {
                        if mode == .capture {
                            Button {
                                pasteClipboard()
                            } label: {
                                Label("粘贴截图/文件", systemImage: "doc.on.clipboard")
                                    .font(.caption)
                            }
                            .buttonStyle(.glass)
                            .controlSize(.small)
                            .keyboardShortcut("v", modifiers: [.command, .shift])
                        }

                        if let feedback {
                            Text(feedback)
                                .font(.caption)
                                .foregroundStyle(MacTheme.accent)
                        }

                        Spacer()

                        Button("取消") { onClose() }
                            .buttonStyle(.glass)
                            .keyboardShortcut(.escape, modifiers: [])

                        Button {
                            Task { await submit() }
                        } label: {
                            if isSubmitting {
                                ProgressView().controlSize(.small)
                            } else {
                                Text(mode == .capture ? "记下来" : "去提问")
                            }
                        }
                        .buttonStyle(.glassProminent)
                        .tint(MacTheme.accent)
                        .disabled(
                            isSubmitting
                                || (text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && attachments.isEmpty)
                        )
                    }
                }
            }
            .padding(18)
            .frame(width: 560, height: 290)
            .glassEffect(
                isDropTargeted ? .regular.tint(MacTheme.accent.opacity(0.18)) : .regular,
                in: .rect(cornerRadius: 24, style: .continuous)
            )
        }
        .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in
            guard mode == .capture else { return false }
            var matched = false
            for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                matched = true
                provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                    let url: URL?
                    if let data = item as? Data {
                        url = URL(dataRepresentation: data, relativeTo: nil)
                    } else if let direct = item as? URL {
                        url = direct
                    } else {
                        url = nil
                    }
                    guard let url else { return }
                    Task { @MainActor in
                        let staged = MacAttachmentHelper.stage(urls: [url])
                        attachments.append(contentsOf: staged.attachments)
                    }
                }
            }
            return matched
        }
    }

    private func pasteClipboard() {
        switch MacAttachmentHelper.readPasteboard(timeZone: env.session.timeZone) {
        case .attachments(let items):
            attachments.append(contentsOf: items)
        case .text(let pasted):
            text = text.isEmpty ? pasted : text + "\n" + pasted
        case .empty:
            break
        }
    }

    private func removeAttachment(id: String) {
        if let idx = attachments.firstIndex(where: { $0.id == id }) {
            let removed = attachments.remove(at: idx)
            removed.cleanupIfTemporary()
        }
    }

    private func submit() async {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if mode == .ask {
            guard !trimmed.isEmpty else { return }
            text = ""
            onClose()
            env.askFromQuickPanel(trimmed)
            return
        }

        guard !trimmed.isEmpty || !attachments.isEmpty else { return }
        isSubmitting = true
        feedback = nil
        defer { isSubmitting = false }
        let now = Date()
        do {
            if attachments.isEmpty {
                _ = try await env.textCapture.send(
                    text: trimmed,
                    capturedAt: now,
                    idempotencyKey: UUID().uuidString
                )
            } else {
                for (index, item) in attachments.enumerated() {
                    let upload = ShareFileUpload(
                        fileURL: item.fileURL,
                        fileName: item.fileName,
                        mimeType: item.mimeType,
                        caption: index == 0 && !trimmed.isEmpty ? trimmed : nil,
                        capturedAt: now,
                        takenAt: nil,
                        idempotencyKey: UUID().uuidString
                    )
                    _ = try await env.fileCapture.send(upload)
                }
                for item in attachments { item.cleanupIfTemporary() }
                attachments.removeAll()
            }
            text = ""
            env.captureRefreshTick += 1
            feedback = "已记下"
            try? await Task.sleep(for: .milliseconds(450))
            feedback = nil
            onClose()
        } catch {
            feedback = MacErrorText.message(for: error)
        }
    }
}
