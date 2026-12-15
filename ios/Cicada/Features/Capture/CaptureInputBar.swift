import CicadaDomain
import PhotosUI
import SwiftUI
import UIKit

/// 「记」的输入栏：附件（照片、文件）、拍照、文字框、录音 / 保存。录音时换成录音条。
struct CaptureInputBar: View {
    let feature: CaptureFeature
    /// 草稿：每次改动都存在本机，App 被结束也不丢字。
    @AppStorage("capture.draft") private var text = ""
    @Environment(\.timeZone) private var timeZone
    @FocusState private var focused: Bool
    @State private var showsPhotos = false
    @State private var showsFiles = false
    @State private var showsCamera = false
    /// 刚拍的照片：等相机关掉后再交给「保存附件」，免得两个弹出界面撞在一起。
    @State private var cameraPhoto: UIImage?
    @State private var photoSelection: [PhotosPickerItem] = []

    private var trimmed: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if CaptureLink.isSingleLink(text) {
                Label("将保存为链接", systemImage: "link")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if feature.recorder.isActive {
                RecordingBar(recorder: feature.recorder) {
                    feature.finishRecording()
                } onCancel: {
                    feature.recorder.cancel()
                }
            } else {
                inputRow
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(.bar)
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
        HStack(alignment: .bottom, spacing: 10) {
            Menu {
                Button("照片", systemImage: "photo.on.rectangle") { showsPhotos = true }
                Button("文件", systemImage: "folder") { showsFiles = true }
            } label: {
                Image(systemName: "plus.circle.fill")
                    .font(.title2)
                    .frame(minWidth: 32, minHeight: 36)
            }
            .accessibilityLabel("添加照片或文件")
            Button {
                showsCamera = true
            } label: {
                Image(systemName: "camera")
                    .font(.title3)
                    .frame(minWidth: 32, minHeight: 36)
            }
            .disabled(!UIImagePickerController.isSourceTypeAvailable(.camera))
            .accessibilityLabel("拍照")
            TextField("想到什么，写下来…", text: $text, axis: .vertical)
                .lineLimit(1...6)
                .focused($focused)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(.fill.tertiary, in: .rect(cornerRadius: 18))
            if trimmed.isEmpty {
                Button {
                    focused = false
                    Task { await feature.recorder.start() }
                } label: {
                    Image(systemName: "mic.fill")
                        .font(.title3)
                        .frame(minWidth: 32, minHeight: 36)
                }
                .accessibilityLabel("录音")
            } else {
                Button(action: save) {
                    Image(systemName: "arrow.up.circle.fill")
                        .font(.title)
                        .frame(minWidth: 32, minHeight: 36)
                }
                .accessibilityLabel("保存")
            }
        }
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
            Image(systemName: "record.circle")
                .foregroundStyle(.red)
                .symbolEffect(.pulse, isActive: !preparing)
            if preparing {
                Text("准备录音…")
                    .foregroundStyle(.secondary)
            } else {
                Text(RecordingLimits.clock(recorder.elapsed))
                    .font(.body.monospacedDigit())
                    .accessibilityLabel("录音时长 \(RecordingLimits.clock(recorder.elapsed))")
            }
            Spacer()
            Button("取消", role: .cancel, action: onCancel)
                .buttonStyle(.bordered)
            Button("完成", action: onDone)
                .buttonStyle(.borderedProminent)
                .disabled(preparing)
        }
        .padding(.vertical, 4)
    }
}
