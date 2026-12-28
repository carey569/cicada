import AppKit
import CicadaDomain
import Foundation
import UniformTypeIdentifiers

/// 准备上传的本地附件（来自拖拽、文件选择器或 ⌘V 粘贴的截图/文件）。
struct MacStagedAttachment: Identifiable, Sendable {
    let id: String
    let fileURL: URL
    let fileName: String
    let mimeType: String
    let byteCount: Int64
    let isTemporary: Bool
    let isImage: Bool

    /// 供界面展示缩略图（仅在主线程调用）。
    @MainActor
    func previewImage() -> NSImage? {
        guard isImage else { return nil }
        return NSImage(contentsOf: fileURL)
    }

    func cleanupIfTemporary() {
        if isTemporary {
            try? FileManager.default.removeItem(at: fileURL)
        }
    }
}

/// 剪贴板读取结果。
enum MacPasteResult {
    case attachments([MacStagedAttachment])
    case text(String)
    case empty
}

/// 处理文件拖拽、文件选择与剪贴板图片/文件提取的工具。
enum MacAttachmentHelper {
    private static let tempDirName = "cicada-mac-staged"

    /// 从选定或拖入的文件 URL 构造附件清单（自动过滤目录、超过 50 MB、超过 20 个）。
    static func stage(urls: [URL]) -> (attachments: [MacStagedAttachment], notices: [String]) {
        let regularFiles = urls.filter { url in
            guard url.isFileURL else { return false }
            let values = try? url.resourceValues(forKeys: [.isRegularFileKey, .isDirectoryKey])
            return (values?.isDirectory ?? false) == false
        }
        let selection = CaptureLimits.select(regularFiles) { url in
            (try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize.map(Int64.init)
        }
        var staged: [MacStagedAttachment] = []
        for url in selection.kept {
            if let item = makeAttachment(from: url, isTemporary: false) {
                staged.append(item)
            }
        }
        return (staged, selection.notices)
    }

    /// 从剪贴板读取图片、文件或纯文本（优先识别文件与截图，用于 ⌘V 一键粘贴截图/文件）。
    @MainActor
    static func readPasteboard(_ pasteboard: NSPasteboard = .general, timeZone: TimeZone = .current) -> MacPasteResult {
        if let urls = pasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true])
            as? [URL],
            !urls.isEmpty
        {
            let result = stage(urls: urls)
            if !result.attachments.isEmpty {
                return .attachments(result.attachments)
            }
        }

        if let imageData = extractImageData(from: pasteboard),
            let attachment = writeClipboardImage(imageData, timeZone: timeZone)
        {
            return .attachments([attachment])
        }

        if let text = pasteboard.string(forType: .string), !text.isEmpty {
            return .text(text)
        }
        return .empty
    }

    /// 剪贴板里当前是否包含可直接作为附件上传的图片或文件。
    @MainActor
    static func pasteboardHasAttachment(_ pasteboard: NSPasteboard = .general) -> Bool {
        if let urls = pasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true])
            as? [URL],
            !urls.isEmpty
        {
            return true
        }
        let types = pasteboard.types ?? []
        return types.contains(.png) || types.contains(.tiff)
            || types.contains(NSPasteboard.PasteboardType(UTType.jpeg.identifier))
    }

    // MARK: - 内部

    private static func makeAttachment(from url: URL, isTemporary: Bool) -> MacStagedAttachment? {
        let size = (try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize.map(Int64.init) ?? 0
        guard size > 0, size <= CaptureLimits.maxFileBytes else { return nil }
        let ext = url.pathExtension
        let utType = UTType(filenameExtension: ext)
        let mime = utType?.preferredMIMEType ?? "application/octet-stream"
        let isImage = utType?.conforms(to: .image) ?? mime.hasPrefix("image/")
        return MacStagedAttachment(
            id: UUID().uuidString,
            fileURL: url,
            fileName: url.lastPathComponent,
            mimeType: mime,
            byteCount: size,
            isTemporary: isTemporary,
            isImage: isImage
        )
    }

    @MainActor
    private static func extractImageData(from pasteboard: NSPasteboard) -> (data: Data, ext: String, mime: String)? {
        if let png = pasteboard.data(forType: .png), !png.isEmpty {
            return (png, "png", "image/png")
        }
        if let jpeg = pasteboard.data(forType: NSPasteboard.PasteboardType(UTType.jpeg.identifier)), !jpeg.isEmpty {
            return (jpeg, "jpg", "image/jpeg")
        }
        if let tiff = pasteboard.data(forType: .tiff),
            let rep = NSBitmapImageRep(data: tiff),
            let png = rep.representation(using: .png, properties: [:])
        {
            return (png, "png", "image/png")
        }
        return nil
    }

    private static func writeClipboardImage(
        _ payload: (data: Data, ext: String, mime: String),
        timeZone: TimeZone
    ) -> MacStagedAttachment? {
        let dir = FileManager.default.temporaryDirectory.appending(path: tempDirName, directoryHint: .isDirectory)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let name = CaptureNaming.fileName(prefix: "截图", at: Date(), timeZone: timeZone, extension: payload.ext)
        let target = dir.appending(path: "\(UUID().uuidString)-\(name)", directoryHint: .notDirectory)
        do {
            try payload.data.write(to: target, options: .atomic)
            return MacStagedAttachment(
                id: UUID().uuidString,
                fileURL: target,
                fileName: name,
                mimeType: payload.mime,
                byteCount: Int64(payload.data.count),
                isTemporary: true,
                isImage: true
            )
        } catch {
            return nil
        }
    }
}
