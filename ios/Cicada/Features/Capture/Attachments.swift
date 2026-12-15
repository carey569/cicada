import CicadaApplication
import CicadaDomain
import CoreTransferable
import Foundation
import ImageIO
import Observation
import PhotosUI
import SwiftUI
import UIKit
import UniformTypeIdentifiers
import os

/// 选中、还没保存的一个附件（临时文件，每个放在自己的临时目录里）。
struct SelectedAttachment: Identifiable, Sendable {
    let id = UUID()
    /// 临时文件。
    let url: URL
    /// 原来的文件名（上传用）。
    let fileName: String
    /// 类型。
    let mimeType: String
    /// 字节数。
    let byteCount: Int64
    /// 拍摄时间直接给定（拍照：就是现在）；nil 时从 EXIF 读。
    let takenAt: Date?
    /// 自己的临时目录（保存或放弃后整个删掉）；没复制过来的（超过 50 MB、只为了提示）为 nil，不能删。
    let folder: URL?

    /// 是不是图片。
    var isImage: Bool { mimeType.hasPrefix("image/") }
}

/// 选中照片或文件后弹出的「保存附件」：预览、可选的附言、「原图」开关、保存（和网页版一致）。
///
/// 多选时每个文件存成一条记录，附言加到每一条上；中途失败（如本机空间不足）就停下，没保存的留在面板里。
@MainActor
@Observable
final class AttachmentDraft {
    /// 记住上次是否选了「原图」。
    static let originalKey = "capture.originalPhotos"

    /// 选中的附件。
    private(set) var items: [SelectedAttachment] = []
    /// 正在读取选中的照片或文件。
    private(set) var isLoading = false
    /// 正在保存时的进度。
    private(set) var progress: (done: Int, total: Int)?
    /// 照片按原图上传（不压缩）；记在本机。
    private(set) var original = UserDefaults.standard.bool(forKey: AttachmentDraft.originalKey)
    /// 附言。
    var caption = ""

    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada", category: "attachments")

    /// 面板要不要显示。
    var isPresented: Bool { !items.isEmpty || isLoading }

    /// 正在保存。
    var isSaving: Bool { progress != nil }

    /// 有照片（显示「原图」开关）。
    var hasPhotos: Bool { items.contains(where: \.isImage) }

    /// 照片一共多大。
    var photoBytes: Int64 { items.filter(\.isImage).reduce(0) { $0 + $1.byteCount } }

    /// 切换「原图」。
    func setOriginal(_ value: Bool) {
        original = value
        UserDefaults.standard.set(value, forKey: Self.originalKey)
    }

    /// 开始读取（显示面板和进度）。
    func beginLoading() {
        guard !isSaving else { return }
        discard(items)
        items = []
        caption = ""
        isLoading = true
    }

    /// 读完了：超过 50 MB 的跳过，最多保留 20 个；返回要给用户的提示。
    func finishLoading(_ loaded: [SelectedAttachment]) -> [String] {
        isLoading = false
        let selection = CaptureLimits.select(loaded) { $0.byteCount }
        let kept = Set(selection.kept.map(\.id))
        discard(loaded.filter { !kept.contains($0.id) })
        items = selection.kept
        return selection.notices
    }

    /// 去掉选错的一个。
    func remove(_ id: UUID) {
        guard !isSaving, let item = items.first(where: { $0.id == id }) else { return }
        discard([item])
        items.removeAll { $0.id == id }
    }

    /// 放弃全部。
    func cancel() {
        guard !isSaving else { return }
        discard(items)
        items = []
        caption = ""
        isLoading = false
    }

    /// 逐个处理（压缩、读拍摄时间）后写进离线队列。
    ///
    /// - Returns: 出错时的提示；全部保存好时为 nil。
    func save(into feature: CaptureFeature) async -> String? {
        guard !isSaving, !items.isEmpty else { return nil }
        let batch = items
        let original = original
        let caption = caption
        progress = (0, batch.count)
        defer { progress = nil }
        for (index, item) in batch.enumerated() {
            do {
                let file = try await AttachmentProcessor.prepare(item, original: original, caption: caption)
                try await feature.saveFile(file)
                discard([item])
                items.removeAll { $0.id == item.id }
                progress = (index + 1, batch.count)
            } catch {
                logger.error("保存附件失败：\(String(describing: error), privacy: .public)")
                if case CaptureLocalError.fileTooLarge = error { return "文件太大（不能超过 50 MB）" }
                return "保存失败：本机存储空间可能不足，请先联网上传已有的记录"
            }
        }
        self.caption = ""
        return nil
    }

    private func discard(_ attachments: [SelectedAttachment]) {
        for folder in attachments.compactMap(\.folder) {
            try? FileManager.default.removeItem(at: folder)
        }
    }
}

/// 读取选中的照片和文件，保存前压缩照片、读拍摄时间。
enum AttachmentProcessor {
    /// 「文件」能选的类型（和网页版一致）：图片、音频、PDF、DOCX、TXT、Markdown。
    static let fileTypes: [UTType] = [
        .image, .audio, .pdf, .plainText,
        UTType("org.openxmlformats.wordprocessingml.document") ?? .data,
        UTType("net.daringfireball.markdown") ?? UTType(filenameExtension: "md") ?? .plainText,
    ]

    /// 照片选择器选中的一张（原来的编码，如 HEIC）。
    struct PickedPhoto: Transferable {
        let attachment: SelectedAttachment

        static var transferRepresentation: some TransferRepresentation {
            FileRepresentation(importedContentType: .image) { received in
                PickedPhoto(attachment: try AttachmentProcessor.copy(received.file, takenAt: nil))
            }
        }
    }

    /// 读取照片选择器选中的照片（逐张复制到临时目录）。读不出来的跳过。
    static func load(_ items: [PhotosPickerItem]) async -> [SelectedAttachment] {
        var loaded: [SelectedAttachment] = []
        for item in items {
            if let photo = try? await item.loadTransferable(type: PickedPhoto.self) {
                loaded.append(photo.attachment)
            }
        }
        return loaded
    }

    /// 读取文件选择器选中的文件。超过 50 MB 的不复制，只留大小（随后被跳过并提示）。
    static func load(_ urls: [URL]) async -> [SelectedAttachment] {
        await Task.detached(priority: .userInitiated) {
            var loaded: [SelectedAttachment] = []
            for url in urls {
                let accessing = url.startAccessingSecurityScopedResource()
                defer { if accessing { url.stopAccessingSecurityScopedResource() } }
                let size = Int64((try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize ?? 0)
                if size > CaptureLimits.maxFileBytes {
                    // 不复制，只为了算出「超过 50 MB，已跳过」；没有临时目录，不会被删。
                    loaded.append(
                        SelectedAttachment(
                            url: url, fileName: url.lastPathComponent, mimeType: mimeType(of: url), byteCount: size,
                            takenAt: nil, folder: nil))
                    continue
                }
                if let attachment = try? copy(url, takenAt: nil) {
                    loaded.append(attachment)
                }
            }
            return loaded
        }.value
    }

    /// 系统相机拍的照片：存成 JPEG，拍摄时间就是现在。
    static func cameraPhoto(_ image: UIImage, at date: Date, timeZone: TimeZone) -> SelectedAttachment? {
        guard let data = image.jpegData(compressionQuality: 0.92) else { return nil }
        let folder = makeFolder()
        let name = CaptureNaming.fileName(prefix: "照片", at: date, timeZone: timeZone, extension: "jpg")
        let url = folder.appending(path: name, directoryHint: .notDirectory)
        do {
            try data.write(to: url)
        } catch {
            try? FileManager.default.removeItem(at: folder)
            return nil
        }
        return SelectedAttachment(
            url: url, fileName: name, mimeType: "image/jpeg", byteCount: Int64(data.count), takenAt: date,
            folder: folder)
    }

    /// 保存前的处理：照片先读出拍摄时间（压缩会丢掉 EXIF），不要原图时再按规则压缩成 JPEG。
    static func prepare(_ item: SelectedAttachment, original: Bool, caption: String) async throws -> NewCaptureFile {
        try await Task.detached(priority: .userInitiated) {
            guard FileManager.default.fileExists(atPath: item.url.path(percentEncoded: false)) else {
                throw CaptureLocalError.fileMissing
            }
            var url = item.url
            var name = item.fileName
            var mime = item.mimeType
            var takenAt = item.takenAt
            if item.isImage {
                let info = imageInfo(item.url)
                takenAt = takenAt ?? info?.takenAt
                if !ImageCompression.keepsOriginal(mimeType: item.mimeType, originalRequested: original),
                    let info,
                    ImageCompression.needsCompression(
                        width: info.width, height: info.height, byteCount: item.byteCount, mimeType: item.mimeType),
                    let compressed = compress(item.url, longEdge: max(info.width, info.height))
                {
                    url = compressed.url
                    name = CaptureNaming.jpegName(item.fileName)
                    mime = "image/jpeg"
                }
            }
            return NewCaptureFile(source: url, fileName: name, mimeType: mime, caption: caption, takenAt: takenAt)
        }.value
    }

    /// 预览用的小图。
    static func thumbnail(_ url: URL, maxPixelSize: CGFloat) async -> UIImage? {
        await Task.detached(priority: .utility) { () -> UIImage? in
            guard let source = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
            let options: [CFString: Any] = [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceThumbnailMaxPixelSize: maxPixelSize,
            ]
            guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else {
                return nil
            }
            return UIImage(cgImage: image)
        }.value
    }

    // MARK: - 内部

    /// 复制到一个新的临时目录，保留文件名。
    nonisolated static func copy(_ source: URL, takenAt: Date?) throws -> SelectedAttachment {
        let folder = makeFolder()
        let name = source.lastPathComponent.isEmpty ? "文件" : source.lastPathComponent
        let target = folder.appending(path: name, directoryHint: .notDirectory)
        do {
            try FileManager.default.copyItem(at: source, to: target)
        } catch {
            try? FileManager.default.removeItem(at: folder)
            throw error
        }
        let attributes = try? FileManager.default.attributesOfItem(atPath: target.path(percentEncoded: false))
        let size = (attributes?[.size] as? NSNumber)?.int64Value ?? 0
        return SelectedAttachment(
            url: target, fileName: name, mimeType: mimeType(of: target), byteCount: size, takenAt: takenAt,
            folder: folder)
    }

    nonisolated static func makeFolder() -> URL {
        let folder = FileManager.default.temporaryDirectory.appending(
            path: "capture-\(UUID().uuidString)", directoryHint: .isDirectory)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }

    /// 按扩展名判断类型（服务器会按文件头再识别一次）。
    nonisolated static func mimeType(of url: URL) -> String {
        let ext = url.pathExtension.lowercased()
        switch ext {
        case "md", "markdown": return "text/markdown"
        case "m4a": return "audio/mp4"
        case "heic": return "image/heic"
        case "jpg", "jpeg": return "image/jpeg"
        default: return UTType(filenameExtension: ext)?.preferredMIMEType ?? "application/octet-stream"
        }
    }

    /// 图片的尺寸和拍摄时间（EXIF 的 DateTimeOriginal + OffsetTimeOriginal，没有时用 TIFF 的 DateTime）。
    nonisolated static func imageInfo(_ url: URL) -> (width: Int, height: Int, takenAt: Date?)? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary),
            let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
            let width = properties[kCGImagePropertyPixelWidth] as? Int,
            let height = properties[kCGImagePropertyPixelHeight] as? Int
        else { return nil }
        let exif = properties[kCGImagePropertyExifDictionary] as? [CFString: Any]
        let tiff = properties[kCGImagePropertyTIFFDictionary] as? [CFString: Any]
        var takenAt: Date?
        if let original = exif?[kCGImagePropertyExifDateTimeOriginal] as? String {
            takenAt = ExifTime.date(
                original, offset: exif?[kCGImagePropertyExifOffsetTimeOriginal] as? String, fallbackTimeZone: .current)
        }
        if takenAt == nil, let plain = tiff?[kCGImagePropertyTIFFDateTime] as? String {
            takenAt = ExifTime.date(
                plain, offset: exif?[kCGImagePropertyExifOffsetTime] as? String, fallbackTimeZone: .current)
        }
        return (width, height, takenAt)
    }

    /// 长边缩到 2048 像素（按 EXIF 方向转正）、JPEG 质量 0.85，写到同一个临时目录。
    /// 解不出来、或压完反而更大时返回 nil（用原文件，和网页版一致）。
    nonisolated static func compress(_ url: URL, longEdge: Int) -> (url: URL, size: Int64)? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary)
        else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: min(longEdge, ImageCompression.maxEdge),
            kCGImageSourceShouldCacheImmediately: true,
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return nil }
        let target = url.deletingLastPathComponent().appending(
            path: "compressed-\(UUID().uuidString).jpg", directoryHint: .notDirectory)
        guard
            let destination = CGImageDestinationCreateWithURL(
                target as CFURL, UTType.jpeg.identifier as CFString, 1, nil)
        else { return nil }
        CGImageDestinationAddImage(
            destination, image, [kCGImageDestinationLossyCompressionQuality: ImageCompression.quality] as CFDictionary)
        guard CGImageDestinationFinalize(destination) else {
            try? FileManager.default.removeItem(at: target)
            return nil
        }
        let attributes = try? FileManager.default.attributesOfItem(atPath: target.path(percentEncoded: false))
        let size = (attributes?[.size] as? NSNumber)?.int64Value ?? .max
        let originalSize =
            ((try? FileManager.default.attributesOfItem(atPath: url.path(percentEncoded: false)))?[.size] as? NSNumber)?
            .int64Value ?? 0
        guard size < originalSize else {
            try? FileManager.default.removeItem(at: target)
            return nil
        }
        return (target, size)
    }
}

/// 系统相机。
struct CameraPicker: UIViewControllerRepresentable {
    /// 拍好了。
    let onCapture: (UIImage) -> Void
    @Environment(\.dismiss) private var dismiss

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let picker = UIImagePickerController()
        picker.sourceType = .camera
        picker.mediaTypes = [UTType.image.identifier]
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ controller: UIImagePickerController, context: Context) {}

    func makeCoordinator() -> Coordinator {
        Coordinator(parent: self)
    }

    /// 相机的代理。
    @MainActor
    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        private let parent: CameraPicker

        init(parent: CameraPicker) {
            self.parent = parent
        }

        func imagePickerController(
            _ picker: UIImagePickerController,
            didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]
        ) {
            if let image = info[.originalImage] as? UIImage {
                parent.onCapture(image)
            }
            parent.dismiss()
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
            parent.dismiss()
        }
    }
}
