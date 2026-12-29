import CicadaDomain
import PhotosUI
import SwiftUI
import UIKit

/// 「记」的输入栏：附件（照片、文件）、拍照、文字框、录音 / 保存。录音时换成录音条。
struct CaptureInputBar: View {
    let feature: CaptureFeature
    let isFocused: FocusState<Bool>.Binding
    /// 草稿：每次改动都存在本机，App 被结束也不丢字。
    @AppStorage("capture.draft") private var text = ""
    @Environment(\.timeZone) private var timeZone
    @State private var showsPhotos = false
    @State private var showsFiles = false
    @State private var showsCamera = false
    /// 刚拍的照片：等相机关掉后再交给「保存附件」，免得两个弹出界面撞在一起。
    @State private var cameraPhoto: UIImage?
    @State private var photoSelection: [PhotosPickerItem] = []
    @State private var sendHapticCount = 0

    private var trimmed: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        GlassEffectContainer(spacing: 10) {
            VStack(alignment: .leading, spacing: 8) {
                if CaptureLink.isSingleLink(text) {
                    Label("将保存为链接", systemImage: "link")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(AppTheme.accent)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        .glassEffect(.regular.tint(AppTheme.accent.opacity(0.18)), in: .capsule)
                        .transition(.opacity.combined(with: .move(edge: .bottom)))
                }
                Group {
                    if feature.recorder.isActive {
                        RecordingBar(recorder: feature.recorder) {
                            sendHapticCount += 1
                            feature.finishRecording()
                        } onCancel: {
                            feature.recorder.cancel()
                        }
                        .transition(.opacity.combined(with: .scale(scale: 0.98)))
                    } else {
                        inputRow
                    }
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.top, 4)
        .padding(.bottom, 8)
        .animation(.snappy(duration: 0.22), value: feature.recorder.isActive)
        .animation(.snappy(duration: 0.2), value: CaptureLink.isSingleLink(text))
        .animation(.snappy(duration: 0.2), value: isFocused.wrappedValue)
        .sensoryFeedback(.impact(weight: .light), trigger: sendHapticCount)
        .photosPicker(
            isPresented: $showsPhotos,
            selection: $photoSelection,
            maxSelectionCount: CaptureLimits.maxBatchFiles,
            matching: .images,
            preferredItemEncoding: .current
        )
        .onChange(of: photoSelection) { loadPickedPhotosIfReady() }
        .onChange(of: showsPhotos) { loadPickedPhotosIfReady() }
        .fileImporter(
            isPresented: $showsFiles,
            allowedContentTypes: AttachmentProcessor.fileTypes,
            allowsMultipleSelection: true
        ) { result in
            guard case .success(let urls) = result, !urls.isEmpty else { return }
            loadFiles(urls)
        }
        .fullScreenCover(isPresented: $showsCamera) {
            if let image = cameraPhoto {
                cameraPhoto = nil
                addCameraPhoto(image)
            }
        } content: {
            CameraPicker { image in
                cameraPhoto = image
            }
            .ignoresSafeArea()
        }
    }

    private var inputRow: some View {
        let focused = isFocused.wrappedValue
        return HStack(alignment: .bottom, spacing: 6) {
            if focused {
                Button {
                    isFocused.wrappedValue = false
                    AppTheme.dismissKeyboard()
                } label: {
                    Image(systemName: "keyboard.chevron.compact.down")
                        .font(.system(size: 19, weight: .medium))
                        .foregroundStyle(.secondary)
                        .frame(width: 32, height: 36)
                }
                .accessibilityLabel("收起键盘")
                .transition(.scale(scale: 0.8).combined(with: .opacity))
            }

            Menu {
                if UIImagePickerController.isSourceTypeAvailable(.camera) {
                    Button("拍照", systemImage: "camera") {
                        isFocused.wrappedValue = false
                        showsCamera = true
                    }
                }
                Button("照片", systemImage: "photo.on.rectangle") {
                    isFocused.wrappedValue = false
                    showsPhotos = true
                }
                Button("文件", systemImage: "folder") {
                    isFocused.wrappedValue = false
                    showsFiles = true
                }
            } label: {
                Image(systemName: "plus.circle.fill")
                    .font(.system(size: 25))
                    .foregroundStyle(.secondary)
                    .frame(width: 32, height: 36)
            }
            .accessibilityLabel("添加照片或文件")

            if !focused {
                Button {
                    showsCamera = true
                } label: {
                    Image(systemName: "camera")
                        .font(.system(size: 19))
                        .foregroundStyle(.secondary)
                        .frame(width: 30, height: 36)
                }
                .disabled(!UIImagePickerController.isSourceTypeAvailable(.camera))
                .accessibilityLabel("拍照")
                .transition(.scale(scale: 0.8).combined(with: .opacity))
            }

            TextField("想到什么，写下来…", text: $text, axis: .vertical)
                .lineLimit(1...5)
                .focused(isFocused)
                .padding(.horizontal, 6)
                .padding(.vertical, 8)

            Button {
                if trimmed.isEmpty {
                    isFocused.wrappedValue = false
                    AppTheme.dismissKeyboard()
                    Task { await feature.recorder.start() }
                } else {
                    sendHapticCount += 1
                    save()
                }
            } label: {
                Image(systemName: trimmed.isEmpty ? "mic.fill" : "arrow.up")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(.white)
                    .contentTransition(.symbolEffect(.replace))
                    .frame(width: 34, height: 34)
                    .glassEffect(.regular.tint(AppTheme.accent).interactive(), in: .circle)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(trimmed.isEmpty ? "录音" : "保存")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .glassEffect(
            focused ? .regular.tint(AppTheme.accent.opacity(0.06)).interactive() : .regular.interactive(),
            in: .rect(cornerRadius: 26, style: .continuous)
        )
    }

    private func save() {
        let value = text
        guard !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        text = ""
        Task {
            // 没存进本机队列时把字放回去（输入框还是空的才放，免得覆盖新写的）。
            if !(await feature.saveText(value)), text.isEmpty {
                text = value
            }
        }
    }

    /// 选择器关掉后再读选中的照片（「保存附件」面板要等选择器关掉才能弹出）。
    private func loadPickedPhotosIfReady() {
        guard !showsPhotos, !photoSelection.isEmpty else { return }
        let items = photoSelection
        photoSelection = []
        loadPhotos(items)
    }

    private func loadPhotos(_ items: [PhotosPickerItem]) {
        let attachments = feature.attachments
        attachments.beginLoading()
        Task {
            let loaded = await AttachmentProcessor.load(items)
            if loaded.count < items.count {
                feature.toast.show("有 \(items.count - loaded.count) 张照片没读出来")
            }
            show(attachments.finishLoading(loaded))
        }
    }

    private func loadFiles(_ urls: [URL]) {
        let attachments = feature.attachments
        attachments.beginLoading()
        Task {
            let loaded = await AttachmentProcessor.load(urls)
            show(attachments.finishLoading(loaded))
        }
    }

    private func addCameraPhoto(_ image: UIImage) {
        let attachments = feature.attachments
        attachments.beginLoading()
        guard let photo = AttachmentProcessor.cameraPhoto(image, at: Date(), timeZone: timeZone) else {
            _ = attachments.finishLoading([])
            feature.toast.show("照片没保存下来，请重拍")
            return
        }
        show(attachments.finishLoading([photo]))
    }

    private func show(_ notices: [String]) {
        guard !notices.isEmpty else { return }
        feature.toast.show(notices.joined(separator: "；"))
    }
}

/// 录音条：● 03:07 [取消] [完成]。麦克风在用时一直显示，保证随时能停下来。
private struct RecordingBar: View {
    let recorder: AudioRecorder
    let onDone: () -> Void
    let onCancel: () -> Void

    var body: some View {
        let preparing = recorder.state == .preparing
        HStack(spacing: 12) {
            Image(systemName: "record.circle.fill")
                .foregroundStyle(.red)
                .symbolEffect(.pulse, isActive: !preparing)
            if preparing {
                Text("准备录音…")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            } else {
                Text(RecordingLimits.clock(recorder.elapsed))
                    .font(.body.monospacedDigit().weight(.medium))
                    .accessibilityLabel("录音时长 \(RecordingLimits.clock(recorder.elapsed))")
            }
            Spacer()
            Button("取消", role: .cancel, action: onCancel)
                .buttonStyle(.glass)
                .controlSize(.small)
            Button("完成", action: onDone)
                .buttonStyle(.glassProminent)
                .tint(.red)
                .controlSize(.small)
                .disabled(preparing)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .glassEffect(.regular.tint(.red.opacity(0.16)), in: .capsule)
    }
}
