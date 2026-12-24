import CicadaDomain
import SwiftUI
import UIKit

/// 分享扩展主界面：支持网页链接、纯文本、图片与文档。
struct ShareSheetView: View {
    @Bindable var model: ShareModel
    @FocusState private var isNoteFocused: Bool

    private static let accent = Color(
        UIColor { traits in
            if traits.userInterfaceStyle == .dark {
                return UIColor(red: 0.28, green: 0.72, blue: 0.54, alpha: 1)
            }
            return UIColor(red: 0.15, green: 0.47, blue: 0.34, alpha: 1)
        }
    )

    var body: some View {
        NavigationStack {
            ZStack {
                Color(.systemGroupedBackground)
                    .ignoresSafeArea()

                content
            }
            .navigationTitle("存到 Cicada")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    if !isSaved {
                        Button("取消") {
                            model.cancel()
                        }
                        .disabled(model.isSaving)
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if case .ready = model.phase, model.mode != .empty {
                        Button(model.errorMessage == nil ? "保存" : "重试") {
                            isNoteFocused = false
                            Task { await model.save() }
                        }
                        .fontWeight(.semibold)
                        .disabled(!model.canSave)
                    }
                }
            }
        }
        .tint(Self.accent)
    }

    private var isSaved: Bool {
        if case .saved = model.phase { return true }
        return false
    }

    @ViewBuilder
    private var content: some View {
        switch model.phase {
        case .loading:
            VStack(spacing: 14) {
                ProgressView()
                    .controlSize(.large)
                Text("正在读取分享内容…")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

        case .notSignedIn(let reason):
            VStack(spacing: 16) {
                iconBadge(systemName: "person.crop.circle.badge.exclamationmark", color: Self.accent, size: 56)
                Text("请先登录 Cicada")
                    .font(.headline)
                Text(reason)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 28)
                Button("知道了") {
                    model.cancel()
                }
                .buttonStyle(.borderedProminent)
                .padding(.top, 6)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

        case .saved(let count):
            VStack(spacing: 14) {
                iconBadge(systemName: "checkmark.circle.fill", color: Self.accent, size: 60)
                Text(count > 1 ? "已保存 \(count) 条记录到 Cicada" : "已保存到 Cicada")
                    .font(.headline)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .transition(.opacity.combined(with: .scale(scale: 0.96)))

        case .ready, .saving:
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if let errorMessage = model.errorMessage {
                        bannerCard(
                            icon: "exclamationmark.triangle.fill",
                            color: .red,
                            messages: [errorMessage]
                        )
                    }
                    if !model.notices.isEmpty {
                        bannerCard(
                            icon: "info.circle.fill",
                            color: .orange,
                            messages: model.notices
                        )
                    }

                    switch model.mode {
                    case .link(let url, let pageTitle):
                        linkSection(url: url, pageTitle: pageTitle)
                    case .text:
                        textSection
                    case .files:
                        filesSection
                    case .empty:
                        emptySection
                    }
                }
                .padding(16)
            }
            .scrollDismissesKeyboard(.interactively)
            .disabled(model.isSaving)
            .overlay(alignment: .bottom) {
                if case .saving(let done, let total) = model.phase {
                    savingBar(done: done, total: total)
                }
            }
        }
    }

    // MARK: - 网页链接

    private func linkSection(url: String, pageTitle: String?) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top, spacing: 12) {
                iconBadge(systemName: "link", color: .blue, size: 40)
                VStack(alignment: .leading, spacing: 4) {
                    if let pageTitle, !pageTitle.isEmpty {
                        Text(pageTitle)
                            .font(.subheadline.weight(.semibold))
                            .lineLimit(2)
                    }
                    Text(url)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .lineLimit(3)
                        .textSelection(.enabled)
                    Text("将保存为链接并自动抓取正文与摘要")
                        .font(.caption)
                        .foregroundStyle(Self.accent)
                        .padding(.top, 2)
                }
                Spacer(minLength: 0)
            }
            .padding(14)
            .background(Color(.secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 14))

            noteField(
                title: "附言（可选）",
                placeholder: "补充为什么存这条链接，或记下此刻的想法…"
            )
        }
    }

    // MARK: - 纯文本

    private var textSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 8) {
                TextEditor(text: $model.text)
                    .focused($isNoteFocused)
                    .frame(minHeight: 160)
                    .scrollContentBackground(.hidden)
                    .font(.body)

                if CaptureLink.isSingleLink(model.text) {
                    Label("将保存为链接", systemImage: "link")
                        .font(.caption)
                        .foregroundStyle(.blue)
                }
            }
            .padding(12)
            .background(Color(.secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 14))
        }
    }

    // MARK: - 图片与文件

    private var filesSection: some View {
        let images = model.files.filter(\.isImage)
        let otherFiles = model.files.filter { !$0.isImage }

        return VStack(alignment: .leading, spacing: 14) {
            if !images.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Label("图片（\(images.count)）", systemImage: "photo.on.rectangle.angled")
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(.secondary)
                        Spacer()
                    }
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 10) {
                            ForEach(images) { item in
                                ShareThumbnailTile(
                                    item: item,
                                    canRemove: model.files.count > 1,
                                    onRemove: { model.removeFile(id: item.id) }
                                )
                            }
                        }
                        .padding(.vertical, 2)
                    }
                }
                .padding(14)
                .background(Color(.secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 14))
            }

            if !otherFiles.isEmpty {
                VStack(spacing: 0) {
                    ForEach(Array(otherFiles.enumerated()), id: \.element.id) { index, item in
                        if index > 0 {
                            Divider().padding(.leading, 56)
                        }
                        HStack(spacing: 12) {
                            iconBadge(
                                systemName: fileIcon(for: item),
                                color: fileColor(for: item),
                                size: 36
                            )
                            VStack(alignment: .leading, spacing: 2) {
                                Text(item.fileName)
                                    .font(.subheadline.weight(.medium))
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                Text(byteCountText(item.byteCount))
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer(minLength: 8)
                            if model.files.count > 1 {
                                Button {
                                    model.removeFile(id: item.id)
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .foregroundStyle(.tertiary)
                                        .font(.title3)
                                }
                                .buttonStyle(.plain)
                                .accessibilityLabel("移除 \(item.fileName)")
                            }
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                    }
                }
                .background(Color(.secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 14))
            }

            if model.hasPhotos {
                Toggle(isOn: $model.originalPhotos) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("原图上传")
                            .font(.subheadline.weight(.medium))
                        Text("关闭时自动压缩到长边 2048px（当前图片共 \(byteCountText(model.photoBytes))）")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 12)
                .background(Color(.secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 14))
            }

            noteField(
                title: "附言（可选）",
                placeholder: model.files.count > 1 ? "这段附言会加到每一条记录上…" : "补充说明、关键词或想法…"
            )
        }
    }

    // MARK: - 空状态

    private var emptySection: some View {
        VStack(spacing: 12) {
            iconBadge(systemName: "tray", color: .secondary, size: 48)
            Text("没有可保存的内容")
                .font(.headline)
            Text("支持网页链接、文字、图片、音频、PDF、DOCX、TXT 与 Markdown（单文件不超过 50 MB）。")
                .font(.footnote)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 20)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 48)
    }

    // MARK: - 通用组件

    private func noteField(title: String, placeholder: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.footnote.weight(.medium))
                .foregroundStyle(.secondary)
                .padding(.leading, 4)
            TextField(placeholder, text: $model.note, axis: .vertical)
                .focused($isNoteFocused)
                .lineLimit(3...6)
                .padding(12)
                .background(Color(.secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 14))
        }
    }

    private func bannerCard(icon: String, color: Color, messages: [String]) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon)
                .foregroundStyle(color)
                .font(.subheadline)
                .padding(.top, 1)
            VStack(alignment: .leading, spacing: 4) {
                ForEach(messages, id: \.self) { message in
                    Text(message)
                        .font(.footnote)
                        .foregroundStyle(.primary)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(color.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
    }

    private func savingBar(done: Int, total: Int) -> some View {
        HStack(spacing: 12) {
            ProgressView()
                .tint(Self.accent)
            if total > 1 {
                Text("正在保存到 Cicada（\(min(done + 1, total)) / \(total)）…")
                    .font(.subheadline.weight(.medium))
            } else {
                Text("正在保存到 Cicada…")
                    .font(.subheadline.weight(.medium))
            }
            Spacer()
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 14)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 16))
        .shadow(color: .black.opacity(0.08), radius: 12, y: 4)
        .padding(16)
    }

    private func iconBadge(systemName: String, color: Color, size: CGFloat) -> some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.26, style: .continuous)
                .fill(color.opacity(0.14))
                .frame(width: size, height: size)
            Image(systemName: systemName)
                .font(.system(size: size * 0.46, weight: .semibold))
                .foregroundStyle(color)
        }
    }

    private func fileIcon(for item: SharedFileItem) -> String {
        if item.mimeType.hasPrefix("audio/") { return "waveform" }
        if item.mimeType == "application/pdf" { return "doc.richtext.fill" }
        return "doc.text.fill"
    }

    private func fileColor(for item: SharedFileItem) -> Color {
        if item.mimeType.hasPrefix("audio/") { return .indigo }
        return .orange
    }

    private func byteCountText(_ bytes: Int64) -> String {
        ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }
}

/// 单张图片的缩略图方块（异步解码小图，避免占用内存）。
private struct ShareThumbnailTile: View {
    let item: SharedFileItem
    let canRemove: Bool
    let onRemove: () -> Void

    @State private var image: UIImage?

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Group {
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFill()
                } else {
                    ZStack {
                        Color(.tertiarySystemFill)
                        ProgressView()
                    }
                }
            }
            .frame(width: 86, height: 86)
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))

            if canRemove {
                Button(action: onRemove) {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 20))
                        .foregroundStyle(.white, Color.black.opacity(0.6))
                }
                .buttonStyle(.plain)
                .offset(x: 4, y: -4)
                .accessibilityLabel("移除图片")
            }
        }
        .padding(.top, 4)
        .padding(.trailing, 4)
        .task(id: item.id) {
            image = await ShareImageHelper.thumbnail(item.url, maxPixelSize: 220)
        }
    }
}
