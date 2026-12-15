import CicadaDomain
import SwiftUI

/// 「保存附件」面板：预览、可选的附言、「原图」开关（有照片时）、保存。
struct AttachmentSheet: View {
    let feature: CaptureFeature
    @Environment(\.dismiss) private var dismiss
    @State private var problem: String?

    private var draft: AttachmentDraft { feature.attachments }

    var body: some View {
        @Bindable var draft = feature.attachments
        NavigationStack {
            Form {
                if draft.isLoading {
                    HStack {
                        Spacer()
                        ProgressView("正在读取…")
                        Spacer()
                    }
                } else {
                    Section {
                        previews
                    } footer: {
                        if draft.items.count > 1 {
                            Text("每个文件存成一条记录，说明会加到每一条上。")
                        }
                    }
                    Section("加一段说明（可选）") {
                        TextField("说明", text: $draft.caption, axis: .vertical)
                            .lineLimit(2...5)
                            .disabled(draft.isSaving)
                    }
                    if draft.hasPhotos {
                        Section {
                            Toggle(
                                "原图（\(ByteCountFormatter.string(fromByteCount: draft.photoBytes, countStyle: .file))）",
                                isOn: Binding(get: { draft.original }, set: { draft.setOriginal($0) })
                            )
                            .disabled(draft.isSaving)
                        } footer: {
                            Text(
                                draft.original
                                    ? "不压缩，保留拍摄信息和定位，占用的流量和空间更多"
                                    : "不选原图时照片压缩到长边 2048 像素再上传")
                        }
                    }
                }
            }
            .navigationTitle(draft.items.count > 1 ? "保存附件（\(draft.items.count) 个）" : "保存附件")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") {
                        draft.cancel()
                        dismiss()
                    }
                    .disabled(draft.isSaving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(saveTitle, action: save)
                        .disabled(draft.isSaving || draft.isLoading || draft.items.isEmpty)
                }
            }
            .interactiveDismissDisabled(draft.isSaving)
            .errorAlert($problem)
        }
        .presentationDetents([.medium, .large])
    }

    private var saveTitle: String {
        guard let progress = draft.progress, progress.total > 1 else { return "保存" }
        return "正在保存 \(min(progress.done + 1, progress.total))/\(progress.total)…"
    }

    @ViewBuilder
    private var previews: some View {
        if draft.items.count == 1, let item = draft.items.first {
            AttachmentPreview(item: item, size: 220)
                .frame(maxWidth: .infinity)
        } else {
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 4), spacing: 8) {
                ForEach(Array(draft.items.enumerated()), id: \.element.id) { index, item in
                    AttachmentPreview(item: item, size: 80)
                        .overlay(alignment: .topTrailing) {
                            Button {
                                draft.remove(item.id)
                            } label: {
                                Image(systemName: "xmark.circle.fill")
                                    .symbolRenderingMode(.palette)
                                    .foregroundStyle(.white, .black.opacity(0.6))
                                    .font(.title3)
                            }
                            .buttonStyle(.borderless)
                            .disabled(draft.isSaving)
                            .accessibilityLabel("移除第 \(index + 1) 个")
                            .padding(2)
                        }
                }
            }
            .padding(.vertical, 4)
        }
    }

    private func save() {
        Task {
            if let problem = await draft.save(into: feature) {
                self.problem = problem
            } else {
                dismiss()
            }
        }
    }
}

/// 一个附件的预览：图片显示缩略图，其它显示文件名和大小。
private struct AttachmentPreview: View {
    let item: SelectedAttachment
    let size: CGFloat
    @State private var image: UIImage?

    var body: some View {
        Group {
            if item.isImage {
                ZStack {
                    Rectangle().fill(.quaternary)
                    if let image {
                        Image(uiImage: image)
                            .resizable()
                            .aspectRatio(contentMode: size > 100 ? .fit : .fill)
                    } else {
                        ProgressView()
                    }
                }
                .frame(width: size > 100 ? nil : size, height: size)
                .frame(maxWidth: size > 100 ? .infinity : size)
                .clipShape(.rect(cornerRadius: 8))
                .accessibilityLabel(item.fileName)
            } else {
                VStack(spacing: 4) {
                    Image(systemName: item.mimeType.hasPrefix("audio/") ? "waveform" : "doc")
                        .font(size > 100 ? .largeTitle : .title3)
                        .foregroundStyle(.secondary)
                    Text(item.fileName)
                        .font(.caption)
                        .lineLimit(size > 100 ? 2 : 1)
                        .truncationMode(.middle)
                    Text(ByteCountFormatter.string(fromByteCount: item.byteCount, countStyle: .file))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
                .padding(6)
                .frame(width: size > 100 ? nil : size, height: size > 100 ? nil : size)
                .frame(maxWidth: size > 100 ? .infinity : size)
                .background(.quaternary, in: .rect(cornerRadius: 8))
            }
        }
        .task(id: item.id) {
            guard item.isImage else { return }
            image = await AttachmentProcessor.thumbnail(item.url, maxPixelSize: size * 3)
        }
    }
}
