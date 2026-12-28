import Carbon
import Foundation
import Observation
import os

/// 可选的全局快捷键预设（Carbon `RegisterEventHotKey`，无需辅助功能权限）。
enum GlobalHotkeyPreset: String, CaseIterable, Identifiable, Sendable {
    case optionSpace
    case controlShiftC
    case commandShiftJ
    case disabled

    var id: String { rawValue }

    var label: String {
        switch self {
        case .optionSpace: "⌥ Space（Option + 空格）"
        case .controlShiftC: "⌃⇧ C（Control + Shift + C）"
        case .commandShiftJ: "⌘⇧ J（Command + Shift + J）"
        case .disabled: "关闭全局快捷键"
        }
    }

    var shortBadge: String {
        switch self {
        case .optionSpace: "⌥ Space"
        case .controlShiftC: "⌃⇧ C"
        case .commandShiftJ: "⌘⇧ J"
        case .disabled: "已关闭"
        }
    }

    fileprivate var keyCodeAndModifiers: (UInt32, UInt32)? {
        switch self {
        case .optionSpace:
            return (UInt32(kVK_Space), UInt32(optionKey))
        case .controlShiftC:
            return (UInt32(kVK_ANSI_C), UInt32(controlKey | shiftKey))
        case .commandShiftJ:
            return (UInt32(kVK_ANSI_J), UInt32(cmdKey | shiftKey))
        case .disabled:
            return nil
        }
    }
}

/// 全局快捷键管理器：任意应用下按下快捷键即刻呼出 / 收起 Cicada 悬浮快速面板。
@MainActor
@Observable
final class GlobalHotkeyManager {
    private static let defaultsKey = "mac.globalHotkeyPreset"
    private static let hotKeySignature: OSType = 0x4349_4344  // "CICD"
    private static let hotKeyID: UInt32 = 1

    private(set) var preset: GlobalHotkeyPreset
    private(set) var registrationFailed = false

    @ObservationIgnored var onTrigger: (() -> Void)?

    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada.mac", category: "hotkey")
    @ObservationIgnored private var hotKeyRef: EventHotKeyRef?
    @ObservationIgnored private var eventHandlerRef: EventHandlerRef?

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        if let raw = defaults.string(forKey: Self.defaultsKey),
            let saved = GlobalHotkeyPreset(rawValue: raw)
        {
            preset = saved
        } else {
            preset = .optionSpace
        }
        installHandlerIfNeeded()
        registerCurrentPreset()
    }

    func setPreset(_ next: GlobalHotkeyPreset) {
        preset = next
        defaults.set(next.rawValue, forKey: Self.defaultsKey)
        registerCurrentPreset()
    }

    private func installHandlerIfNeeded() {
        guard eventHandlerRef == nil else { return }
        var eventSpec = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let selfPointer = Unmanaged.passUnretained(self).toOpaque()
        let callback: EventHandlerUPP = { _, event, userData in
            guard let event, let userData else { return noErr }
            var hotKeyID = EventHotKeyID()
            let status = GetEventParameter(
                event,
                EventParamName(kEventParamDirectObject),
                EventParamType(typeEventHotKeyID),
                nil,
                MemoryLayout<EventHotKeyID>.size,
                nil,
                &hotKeyID
            )
            guard status == noErr,
                hotKeyID.signature == GlobalHotkeyManager.hotKeySignature,
                hotKeyID.id == GlobalHotkeyManager.hotKeyID
            else {
                return noErr
            }
            let manager = Unmanaged<GlobalHotkeyManager>.fromOpaque(userData).takeUnretainedValue()
            Task { @MainActor in
                manager.onTrigger?()
            }
            return noErr
        }
        var handler: EventHandlerRef?
        let status = InstallEventHandler(
            GetApplicationEventTarget(),
            callback,
            1,
            &eventSpec,
            selfPointer,
            &handler
        )
        if status == noErr {
            eventHandlerRef = handler
        } else {
            logger.error("安装全局快捷键监听失败：\(status)")
        }
    }

    private func registerCurrentPreset() {
        unregisterCurrent()
        registrationFailed = false
        guard let (keyCode, modifiers) = preset.keyCodeAndModifiers else { return }
        let id = EventHotKeyID(signature: Self.hotKeySignature, id: Self.hotKeyID)
        var ref: EventHotKeyRef?
        let status = RegisterEventHotKey(keyCode, modifiers, id, GetApplicationEventTarget(), 0, &ref)
        if status == noErr, let ref {
            hotKeyRef = ref
            logger.info("已注册全局快捷键：\(self.preset.rawValue, privacy: .public)")
        } else {
            registrationFailed = true
            logger.notice("注册全局快捷键 \(self.preset.rawValue, privacy: .public) 失败：\(status)")
        }
    }

    private func unregisterCurrent() {
        if let hotKeyRef {
            UnregisterEventHotKey(hotKeyRef)
            self.hotKeyRef = nil
        }
    }
}
