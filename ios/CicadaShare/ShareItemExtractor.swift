import CicadaDomain
import Foundation
import ImageIO
import UIKit
import UniformTypeIdentifiers

/// 从系统分享面板里提取出来的一个待上传文件（存放在本次分享的临时目录中）。
struct SharedFileItem: Identifiable, Sendable {
    let id = UUID()
    /// 幂等键：同一次分享里重试上传时保持不变。
    let idempotencyKey: String
    /// 临时目录里的本地文件（超限时为原始路径且不复制）。
    let url: URL
    /// 上传给服务器的文件名。
    let fileName: String
    /// MIME 类型。
    let mimeType: String
    /// 文件大小（字节）。
    let byteCount: Int64

    /// 是不是图片。
    var isImage: Bool { mimeType.hasPrefix("image/") }
}

/// 分享面板解析出的内容类型。
enum ExtractedSharePayload: Sendable {
    /// 网页链接（可选附带系统给的网页标题，仅用于预览卡片）。
    case link(url: String, pageTitle: String?)
    /// 纯文本。
    case text(String)
    /// 一组图片或文件（最多 20 个）。
    case files([SharedFileItem])
    /// 没有可保存的内容。
    case empty
}

/// 一次分享解析的完整结果。
struct ExtractedShare: Sendable {
    let payload: ExtractedSharePayload
    let notices: [String]
    let sessionFolder: URL
}

/// 解析 `NSExtensionItem` 里的网页链接、文本、图片和文件。
///
/// 优先用 `loadFileRepresentation` 把系统给的临时文件直接复制到磁盘临时目录，
/// 避免把大图或大文件整个读进内存，防止触碰 iOS 分享扩展约 120 MB 的内存上限。
enum ShareItemExtractor {
    private static let docxIdentifier = "org.openxmlformats.wordprocessingml.document"
    private static let markdownIdentifier = "net.daringfireball.markdown"

    /// 从分享上下文中提取可保存内容。
    @MainActor
    static func extract(from items: [NSExtensionItem]) async -> ExtractedShare {
        let sessionFolder = makeSessionFolder()
        let collected = await collectProviders(from: items, sessionFolder: sessionFolder)

        // 1. 有图片或本地文件时，优先按文件批量处理。
        if !collected.files.isEmpty {
            let selection = ShareFileSupport.select(
                collected.files,
                fileName: \.fileName,
                mimeType: \.mimeType,
                size: \.byteCount
            )
            let keptIDs = Set(selection.kept.map(\.id))
            for dropped in collected.files where !keptIDs.contains(dropped.id) {
                removeIfInsideSession(dropped.url, sessionFolder: sessionFolder)
            }
            if selection.kept.isEmpty {
                return ExtractedShare(payload: .empty, notices: selection.notices, sessionFolder: sessionFolder)
            }
            return ExtractedShare(
                payload: .files(selection.kept),
                notices: selection.notices,
                sessionFolder: sessionFolder
            )
        }

        // 2. 网页链接。
        if let webURL = collected.webURL {
            let title = cleanedPreviewTitle(
                attributedTitle: collected.attributedTitle,
                plainText: collected.plainText,
                url: webURL
            )
            return ExtractedShare(
                payload: .link(url: webURL, pageTitle: title),
                notices: [],
                sessionFolder: sessionFolder
            )
        }

        // 3. 纯文本（恰好是一个链接时也按链接展示）。
        if let rawText = collected.plainText, let trimmed = ShareTextComposer.composeText(rawText) {
            if CaptureLink.isSingleLink(trimmed) {
                let title = cleanedPreviewTitle(
                    attributedTitle: collected.attributedTitle,
                    plainText: nil,
                    url: trimmed
                )
                return ExtractedShare(
                    payload: .link(url: trimmed, pageTitle: title),
                    notices: [],
                    sessionFolder: sessionFolder
                )
            }
            return ExtractedShare(payload: .text(trimmed), notices: [], sessionFolder: sessionFolder)
        }

        return ExtractedShare(payload: .empty, notices: [], sessionFolder: sessionFolder)
    }

    // MARK: - 收集附件

    private struct CollectedItems: Sendable {
        var files: [SharedFileItem] = []
        var webURL: String?
        var plainText: String?
        var attributedTitle: String?
    }

    @MainActor
    private static func collectProviders(from items: [NSExtensionItem], sessionFolder: URL) async -> CollectedItems {
        var result = CollectedItems()
        var imageIndex = 0
        var fileIndex = 0

        for item in items {
            if result.attributedTitle == nil {
                let title = item.attributedTitle?.string.trimmingCharacters(in: .whitespacesAndNewlines)
                if let title, !title.isEmpty {
                    result.attributedTitle = title
                }
            }
            if result.plainText == nil {
                let body = item.attributedContentText?.string.trimmingCharacters(in: .whitespacesAndNewlines)
                if let body, !body.isEmpty {
                    result.plainText = body
                }
            }
            guard let providers = item.attachments else { continue }

            for provider in providers {
                // 优先识别图片（相册、微信图片、截图）。
                if provider.hasItemConformingToTypeIdentifier(UTType.image.identifier) {
                    imageIndex += 1
                    if let file = await loadImage(provider, index: imageIndex, sessionFolder: sessionFolder) {
                        result.files.append(file)
                    }
                    continue
                }

                // 明确的文件类型（PDF、音频、DOCX、Markdown、本地文件 URL）。
                if let fileTypeID = matchedFileTypeIdentifier(for: provider) {
                    fileIndex += 1
                    if let file = await loadFile(
                        provider,
                        typeIdentifier: fileTypeID,
                        index: fileIndex,
                        sessionFolder: sessionFolder
                    ) {
                        result.files.append(file)
                    }
                    continue
                }

                // URL：区分网页链接与本地文件 URL。
                if provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
                    if let loadedURL = await loadURL(provider) {
                        if loadedURL.isFileURL {
                            fileIndex += 1
                            if let file = await copyFileURL(loadedURL, index: fileIndex, sessionFolder: sessionFolder) {
                                result.files.append(file)
                            }
                        } else if result.webURL == nil,
                            let normalized = ShareTextComposer.normalizedWebURLString(loadedURL)
                        {
                            result.webURL = normalized
                        }
                    }
                    continue
                }

                // 纯文本。
                if provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
                    if let text = await loadText(provider) {
                        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
                        if !trimmed.isEmpty {
                            if result.plainText == nil {
                                result.plainText = trimmed
                            } else if result.plainText != trimmed {
                                result.plainText = "\(result.plainText ?? "")\n\(trimmed)"
                            }
                        }
                    }
                    continue
                }

                // 其它二进制文件兜底（例如视频或压缩包，保留以便给出「暂不支持这类文件」提示）。
                if provider.hasItemConformingToTypeIdentifier(UTType.data.identifier)
                    || provider.hasItemConformingToTypeIdentifier(UTType.movie.identifier)
                {
                    fileIndex += 1
                    let typeID =
                        provider.hasItemConformingToTypeIdentifier(UTType.movie.identifier)
                        ? UTType.movie.identifier
                        : UTType.data.identifier
                    if let file = await loadFile(
                        provider,
                        typeIdentifier: typeID,
                        index: fileIndex,
                        sessionFolder: sessionFolder
                    ) {
                        result.files.append(file)
                    }
                }
            }
        }

        return result
    }

    private static func matchedFileTypeIdentifier(for provider: NSItemProvider) -> String? {
        if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
            return UTType.fileURL.identifier
        }
        if provider.hasItemConformingToTypeIdentifier(UTType.pdf.identifier) {
            return UTType.pdf.identifier
        }
        if provider.hasItemConformingToTypeIdentifier(UTType.audio.identifier) {
            return UTType.audio.identifier
        }
        if provider.hasItemConformingToTypeIdentifier(docxIdentifier) {
            return docxIdentifier
        }
        if provider.hasItemConformingToTypeIdentifier(markdownIdentifier) {
            return markdownIdentifier
        }
        return nil
    }

    private static func cleanedPreviewTitle(attributedTitle: String?, plainText: String?, url: String) -> String? {
        if let attributedTitle, !attributedTitle.isEmpty, attributedTitle != url {
            return attributedTitle
        }
        if let plainText, !plainText.isEmpty, plainText != url, !CaptureLink.isSingleLink(plainText) {
            let firstLine = plainText.components(separatedBy: .newlines).first?.trimmingCharacters(in: .whitespaces)
            if let firstLine, !firstLine.isEmpty, firstLine.count <= 120 {
                return firstLine
            }
        }
        return nil
    }

    // MARK: - 各类 Provider 读取

    @MainActor
    private static func loadImage(
        _ provider: NSItemProvider,
        index: Int,
        sessionFolder: URL
    ) async -> SharedFileItem? {
        let preferredType = preferredImageTypeIdentifier(for: provider)
        if let copied = await loadFileRepresentation(
            provider,
            typeIdentifier: preferredType,
            fallbackBaseName: "图片-\(index)",
            sessionFolder: sessionFolder
        ) {
            return copied
        }
        // 回退：部分 App（如系统截图、微信）直接传内存里的 UIImage 或 Data。
        return await loadImageFallback(provider, index: index, sessionFolder: sessionFolder)
    }

    private static func preferredImageTypeIdentifier(for provider: NSItemProvider) -> String {
        let candidates = [
            UTType.heic.identifier,
            UTType.jpeg.identifier,
            UTType.png.identifier,
            UTType.gif.identifier,
            UTType.webP.identifier,
            UTType.image.identifier,
        ]
        for candidate in candidates where provider.hasItemConformingToTypeIdentifier(candidate) {
            return candidate
        }
        return UTType.image.identifier
    }

    @MainActor
    private static func loadFile(
        _ provider: NSItemProvider,
        typeIdentifier: String,
        index: Int,
        sessionFolder: URL
    ) async -> SharedFileItem? {
        if typeIdentifier == UTType.fileURL.identifier {
            if let url = await loadURL(provider, typeIdentifier: UTType.fileURL.identifier) {
                if url.isFileURL {
                    return await copyFileURL(url, index: index, sessionFolder: sessionFolder)
                }
            }
        }
        return await loadFileRepresentation(
            provider,
            typeIdentifier: typeIdentifier,
            fallbackBaseName: "文件-\(index)",
            sessionFolder: sessionFolder
        )
    }

    @MainActor
    private static func loadFileRepresentation(
        _ provider: NSItemProvider,
        typeIdentifier: String,
        fallbackBaseName: String,
        sessionFolder: URL
    ) async -> SharedFileItem? {
        let suggestedName = provider.suggestedName
        return await withCheckedContinuation { continuation in
            provider.loadFileRepresentation(forTypeIdentifier: typeIdentifier) { url, _ in
                guard let url else {
                    continuation.resume(returning: nil)
                    return
                }
                let item = copySync(
                    from: url,
                    suggestedName: suggestedName,
                    fallbackBaseName: fallbackBaseName,
                    fallbackTypeIdentifier: typeIdentifier,
                    sessionFolder: sessionFolder
                )
                continuation.resume(returning: item)
            }
        }
    }

    @MainActor
    private static func loadImageFallback(
        _ provider: NSItemProvider,
        index: Int,
        sessionFolder: URL
    ) async -> SharedFileItem? {
        let suggestedName = provider.suggestedName
        return await withCheckedContinuation { continuation in
            provider.loadItem(forTypeIdentifier: UTType.image.identifier, options: nil) { raw, _ in
                if let url = raw as? URL, url.isFileURL {
                    let item = copySync(
                        from: url,
                        suggestedName: suggestedName,
                        fallbackBaseName: "图片-\(index)",
                        fallbackTypeIdentifier: UTType.image.identifier,
                        sessionFolder: sessionFolder
                    )
                    continuation.resume(returning: item)
                    return
                }
                if let data = raw as? Data {
                    let item = writeDataSync(
                        data,
                        suggestedName: suggestedName ?? "图片-\(index).jpg",
                        mimeType: "image/jpeg",
                        sessionFolder: sessionFolder
                    )
                    continuation.resume(returning: item)
                    return
                }
                if let image = raw as? UIImage, let data = image.jpegData(compressionQuality: 0.92) {
                    let name = CaptureNaming.fileName(
                        prefix: "图片",
                        at: Date(),
                        timeZone: .current,
                        extension: "jpg"
                    )
                    let item = writeDataSync(
                        data,
                        suggestedName: name,
                        mimeType: "image/jpeg",
                        sessionFolder: sessionFolder
                    )
                    continuation.resume(returning: item)
                    return
                }
                continuation.resume(returning: nil)
            }
        }
    }

    @MainActor
    private static func loadURL(
        _ provider: NSItemProvider,
        typeIdentifier: String = UTType.url.identifier
    ) async -> URL? {
        await withCheckedContinuation { continuation in
            provider.loadItem(forTypeIdentifier: typeIdentifier, options: nil) { raw, _ in
                if let url = raw as? URL {
                    continuation.resume(returning: url)
                } else if let data = raw as? Data, let text = String(data: data, encoding: .utf8),
                    let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines))
                {
                    continuation.resume(returning: url)
                } else if let text = raw as? String,
                    let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines))
                {
                    continuation.resume(returning: url)
                } else {
                    continuation.resume(returning: nil)
                }
            }
        }
    }

    @MainActor
    private static func loadText(_ provider: NSItemProvider) async -> String? {
        await withCheckedContinuation { continuation in
            provider.loadItem(forTypeIdentifier: UTType.plainText.identifier, options: nil) { raw, _ in
                if let text = raw as? String {
                    continuation.resume(returning: text)
                } else if let attributed = raw as? NSAttributedString {
                    continuation.resume(returning: attributed.string)
                } else if let data = raw as? Data, let text = String(data: data, encoding: .utf8) {
                    continuation.resume(returning: text)
                } else {
                    continuation.resume(returning: nil)
                }
            }
        }
    }

    private static func copyFileURL(_ url: URL, index: Int, sessionFolder: URL) async -> SharedFileItem? {
        await Task.detached(priority: .userInitiated) {
            let accessing = url.startAccessingSecurityScopedResource()
            defer { if accessing { url.stopAccessingSecurityScopedResource() } }
            return copySync(
                from: url,
                suggestedName: nil,
                fallbackBaseName: "文件-\(index)",
                fallbackTypeIdentifier: nil,
                sessionFolder: sessionFolder
            )
        }.value
    }

    // MARK: - 文件复制与类型判断

    private nonisolated static func copySync(
        from source: URL,
        suggestedName: String?,
        fallbackBaseName: String,
        fallbackTypeIdentifier: String?,
        sessionFolder: URL
    ) -> SharedFileItem? {
        let size = fileSize(of: source)
        let name = resolvedFileName(
            source: source,
            suggestedName: suggestedName,
            fallbackBaseName: fallbackBaseName,
            fallbackTypeIdentifier: fallbackTypeIdentifier
        )
        let mime = mimeType(of: source, fileName: name, fallbackTypeIdentifier: fallbackTypeIdentifier)

        // 超过 50 MB 或不支持的类型不复制大文件，只保留元信息让 ShareFileSupport 给出准确提示。
        if size > CaptureLimits.maxFileBytes || !ShareFileSupport.isSupported(fileName: name, mimeType: mime) {
            return SharedFileItem(
                idempotencyKey: UUID().uuidString,
                url: source,
                fileName: name,
                mimeType: mime,
                byteCount: size
            )
        }

        let itemFolder = sessionFolder.appending(path: UUID().uuidString, directoryHint: .isDirectory)
        let target = itemFolder.appending(path: name, directoryHint: .notDirectory)
        do {
            try FileManager.default.createDirectory(at: itemFolder, withIntermediateDirectories: true)
            try FileManager.default.copyItem(at: source, to: target)
        } catch {
            try? FileManager.default.removeItem(at: itemFolder)
            return nil
        }

        let copiedSize = fileSize(of: target)
        return SharedFileItem(
            idempotencyKey: UUID().uuidString,
            url: target,
            fileName: name,
            mimeType: mime,
            byteCount: copiedSize
        )
    }

    private nonisolated static func writeDataSync(
        _ data: Data,
        suggestedName: String,
        mimeType: String,
        sessionFolder: URL
    ) -> SharedFileItem? {
        let itemFolder = sessionFolder.appending(path: UUID().uuidString, directoryHint: .isDirectory)
        let target = itemFolder.appending(path: suggestedName, directoryHint: .notDirectory)
        do {
            try FileManager.default.createDirectory(at: itemFolder, withIntermediateDirectories: true)
            try data.write(to: target)
        } catch {
            try? FileManager.default.removeItem(at: itemFolder)
            return nil
        }
        return SharedFileItem(
            idempotencyKey: UUID().uuidString,
            url: target,
            fileName: suggestedName,
            mimeType: mimeType,
            byteCount: Int64(data.count)
        )
    }

    private nonisolated static func resolvedFileName(
        source: URL,
        suggestedName: String?,
        fallbackBaseName: String,
        fallbackTypeIdentifier: String?
    ) -> String {
        let sourceName = source.lastPathComponent
        let sourceExt = source.pathExtension
        if let suggested = suggestedName?.trimmingCharacters(in: .whitespacesAndNewlines), !suggested.isEmpty {
            let clean = suggested.replacingOccurrences(of: "/", with: "-")
            if (clean as NSString).pathExtension.isEmpty {
                let ext =
                    !sourceExt.isEmpty
                    ? sourceExt
                    : fallbackTypeIdentifier.flatMap { UTType($0)?.preferredFilenameExtension } ?? ""
                return ext.isEmpty ? clean : "\(clean).\(ext)"
            }
            return clean
        }
        if !sourceName.isEmpty {
            return sourceName
        }
        let ext = fallbackTypeIdentifier.flatMap { UTType($0)?.preferredFilenameExtension } ?? ""
        return ext.isEmpty ? fallbackBaseName : "\(fallbackBaseName).\(ext)"
    }

    private nonisolated static func mimeType(
        of url: URL,
        fileName: String,
        fallbackTypeIdentifier: String?
    ) -> String {
        let ext =
            ((fileName as NSString).pathExtension.isEmpty ? url.pathExtension : (fileName as NSString).pathExtension)
            .lowercased()
        switch ext {
        case "md", "markdown": return "text/markdown"
        case "m4a": return "audio/mp4"
        case "heic": return "image/heic"
        case "heif": return "image/heif"
        case "jpg", "jpeg": return "image/jpeg"
        case "png": return "image/png"
        case "webp": return "image/webp"
        case "gif": return "image/gif"
        case "pdf": return "application/pdf"
        case "docx": return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        case "txt": return "text/plain"
        default:
            if !ext.isEmpty, let mime = UTType(filenameExtension: ext)?.preferredMIMEType {
                return mime
            }
            if let fallbackTypeIdentifier, let mime = UTType(fallbackTypeIdentifier)?.preferredMIMEType {
                return mime
            }
            return "application/octet-stream"
        }
    }

    private nonisolated static func fileSize(of url: URL) -> Int64 {
        if let value = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize {
            return Int64(value)
        }
        let attrs = try? FileManager.default.attributesOfItem(atPath: url.path(percentEncoded: false))
        return (attrs?[.size] as? NSNumber)?.int64Value ?? 0
    }

    private nonisolated static func makeSessionFolder() -> URL {
        let folder = FileManager.default.temporaryDirectory.appending(
            path: "cicada-share-\(UUID().uuidString)",
            directoryHint: .isDirectory
        )
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }

    private nonisolated static func removeIfInsideSession(_ url: URL, sessionFolder: URL) {
        let sessionPath = sessionFolder.standardizedFileURL.path(percentEncoded: false)
        let filePath = url.standardizedFileURL.path(percentEncoded: false)
        guard filePath.hasPrefix(sessionPath) else { return }
        try? FileManager.default.removeItem(at: url.deletingLastPathComponent())
    }
}

/// 分享扩展里的图片缩略图、EXIF 拍摄时间读取与按需压缩（不整张解码进内存）。
enum ShareImageHelper {
    /// 准备上传后的文件信息。
    struct PreparedFile: Sendable {
        let url: URL
        let fileName: String
        let mimeType: String
        let takenAt: Date?
        /// 压缩出的临时文件（上传完即删）。
        let temporaryURL: URL?
    }

    /// 生成预览用小图。
    static func thumbnail(_ url: URL, maxPixelSize: CGFloat = 220) async -> UIImage? {
        await Task.detached(priority: .utility) { () -> UIImage? in
            guard
                let source = CGImageSourceCreateWithURL(
                    url as CFURL,
                    [kCGImageSourceShouldCache: false] as CFDictionary
                )
            else { return nil }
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

    /// 读取拍摄时间，非原图模式按与主 App / 网页版相同的规则压缩成 JPEG。
    static func prepareForUpload(_ item: SharedFileItem, original: Bool) async -> PreparedFile {
        await Task.detached(priority: .userInitiated) {
            guard item.isImage else {
                return PreparedFile(
                    url: item.url,
                    fileName: item.fileName,
                    mimeType: item.mimeType,
                    takenAt: nil,
                    temporaryURL: nil
                )
            }
            let info = imageInfo(item.url)
            if !ImageCompression.keepsOriginal(mimeType: item.mimeType, originalRequested: original),
                let info,
                ImageCompression.needsCompression(
                    width: info.width,
                    height: info.height,
                    byteCount: item.byteCount,
                    mimeType: item.mimeType
                ),
                let compressedURL = compress(item.url, longEdge: max(info.width, info.height))
            {
                return PreparedFile(
                    url: compressedURL,
                    fileName: CaptureNaming.jpegName(item.fileName),
                    mimeType: "image/jpeg",
                    takenAt: info.takenAt,
                    temporaryURL: compressedURL
                )
            }
            return PreparedFile(
                url: item.url,
                fileName: item.fileName,
                mimeType: item.mimeType,
                takenAt: info?.takenAt,
                temporaryURL: nil
            )
        }.value
    }

    private nonisolated static func imageInfo(_ url: URL) -> (width: Int, height: Int, takenAt: Date?)? {
        guard
            let source = CGImageSourceCreateWithURL(
                url as CFURL,
                [kCGImageSourceShouldCache: false] as CFDictionary
            ),
            let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
            let width = properties[kCGImagePropertyPixelWidth] as? Int,
            let height = properties[kCGImagePropertyPixelHeight] as? Int
        else { return nil }
        let exif = properties[kCGImagePropertyExifDictionary] as? [CFString: Any]
        let tiff = properties[kCGImagePropertyTIFFDictionary] as? [CFString: Any]
        var takenAt: Date?
        if let original = exif?[kCGImagePropertyExifDateTimeOriginal] as? String {
            takenAt = ExifTime.date(
                original,
                offset: exif?[kCGImagePropertyExifOffsetTimeOriginal] as? String,
                fallbackTimeZone: .current
            )
        }
        if takenAt == nil, let plain = tiff?[kCGImagePropertyTIFFDateTime] as? String {
            takenAt = ExifTime.date(
                plain,
                offset: exif?[kCGImagePropertyExifOffsetTimeOriginal] as? String,
                fallbackTimeZone: .current
            )
        }
        return (width, height, takenAt)
    }

    private nonisolated static func compress(_ url: URL, longEdge: Int) -> URL? {
        guard
            let source = CGImageSourceCreateWithURL(
                url as CFURL,
                [kCGImageSourceShouldCache: false] as CFDictionary
            )
        else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: min(longEdge, ImageCompression.maxEdge),
            kCGImageSourceShouldCacheImmediately: true,
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else {
            return nil
        }
        let target = url.deletingLastPathComponent().appending(
            path: "compressed-\(UUID().uuidString).jpg",
            directoryHint: .notDirectory
        )
        guard
            let destination = CGImageDestinationCreateWithURL(
                target as CFURL,
                UTType.jpeg.identifier as CFString,
                1,
                nil
            )
        else { return nil }
        CGImageDestinationAddImage(
            destination,
            image,
            [kCGImageDestinationLossyCompressionQuality: ImageCompression.quality] as CFDictionary
        )
        guard CGImageDestinationFinalize(destination) else {
            try? FileManager.default.removeItem(at: target)
            return nil
        }
        let compressedSize =
            ((try? FileManager.default.attributesOfItem(atPath: target.path(percentEncoded: false)))?[.size]
            as? NSNumber)?
            .int64Value ?? .max
        let originalSize =
            ((try? FileManager.default.attributesOfItem(atPath: url.path(percentEncoded: false)))?[.size]
            as? NSNumber)?
            .int64Value ?? 0
        guard compressedSize < originalSize else {
            try? FileManager.default.removeItem(at: target)
            return nil
        }
        return target
    }
}
