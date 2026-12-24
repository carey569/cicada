import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation
import os

/// 分享扩展页面的状态与保存流程。
@MainActor
@Observable
final class ShareModel {
    /// 页面阶段。
    enum Phase: Equatable {
        case loading
        case notSignedIn(reason: String)
        case ready
        case saving(done: Int, total: Int)
        case saved(count: Int)
    }

    /// 分享内容的展示模式。
    enum Mode: Equatable {
        case link(url: String, pageTitle: String?)
        case text
        case files
        case empty
    }

    private static let originalPhotosKey = "share.originalPhotos"

    private(set) var phase: Phase = .loading
    private(set) var mode: Mode = .empty
    /// 纯文本模式下的可编辑内容。
    var text = ""
    /// 链接模式或文件模式下的可选附言。
    var note = ""
    /// 文件模式下的待上传文件列表。
    private(set) var files: [SharedFileItem] = []
    /// 图片是否按原图上传（默认压缩，记在扩展的 UserDefaults）。
    var originalPhotos: Bool {
        didSet { UserDefaults.standard.set(originalPhotos, forKey: Self.originalPhotosKey) }
    }
    /// 筛选跳过等提醒。
    private(set) var notices: [String] = []
    /// 保存出错提示。
    private(set) var errorMessage: String?

    @ObservationIgnored private let credentials: CachedTokenStore
    @ObservationIgnored private let textSender: any CaptureTextSender
    @ObservationIgnored private let fileSender: any ShareFileSender
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada", category: "share")
    @ObservationIgnored private var sessionFolder: URL?
    @ObservationIgnored private var textIdempotencyKey = UUID().uuidString
    @ObservationIgnored private var savedCountSoFar = 0
    @ObservationIgnored private var hasLoaded = false

    /// 保存完成后通知宿主关闭扩展。
    @ObservationIgnored var onComplete: (() -> Void)?
    /// 取消时通知宿主关闭扩展。
    @ObservationIgnored var onCancel: (() -> Void)?

    init() {
        originalPhotos = UserDefaults.standard.bool(forKey: Self.originalPhotosKey)
        let mainBundleID = Self.resolveMainBundleIdentifier()
        let tokenStore = CachedTokenStore(backing: KeychainTokenStore(service: "\(mainBundleID).device"))
        let api = APIClient(credentials: tokenStore)
        credentials = tokenStore
        textSender = HTTPCaptureTextSender(client: api)
        fileSender = HTTPShareFileSender(client: api)
    }

    /// 是否包含图片（用于决定是否展示「原图」开关）。
    var hasPhotos: Bool {
        files.contains(where: \.isImage)
    }

    /// 选中图片的总字节数。
    var photoBytes: Int64 {
        files.filter(\.isImage).reduce(0) { $0 + $1.byteCount }
    }

    /// 当前是否允许点「保存」。
    var canSave: Bool {
        guard case .ready = phase else { return false }
        switch mode {
        case .link: return true
        case .text: return ShareTextComposer.composeText(text) != nil
        case .files: return !files.isEmpty
        case .empty: return false
        }
    }

    /// 是否正在上传中。
    var isSaving: Bool {
        if case .saving = phase { return true }
        return false
    }

    /// 读取登录态与系统传入的分享内容。
    func load(from context: NSExtensionContext?) async {
        guard !hasLoaded else { return }
        hasLoaded = true
        phase = .loading
        errorMessage = nil

        let items = (context?.inputItems as? [NSExtensionItem]) ?? []
        let credential = try? await credentials.load()
        guard credential != nil else {
            phase = .notSignedIn(reason: "请先打开 Cicada App 完成登录，再从其它应用直接分享保存。")
            return
        }

        let extracted = await ShareItemExtractor.extract(from: items)
        sessionFolder = extracted.sessionFolder

        notices = extracted.notices
        switch extracted.payload {
        case .link(let url, let pageTitle):
            mode = .link(url: url, pageTitle: pageTitle)
        case .text(let value):
            mode = .text
            text = value
        case .files(let items):
            mode = .files
            files = items
        case .empty:
            mode = .empty
        }
        phase = .ready
    }

    /// 从待上传列表移除某一项。
    func removeFile(id: UUID) {
        guard !isSaving, let index = files.firstIndex(where: { $0.id == id }) else { return }
        let removed = files.remove(at: index)
        removeTempFile(removed.url)
        if files.isEmpty {
            mode = .empty
        }
    }

    /// 保存到 Cicada 服务器。
    func save() async {
        guard canSave else { return }
        errorMessage = nil
        let capturedAt = Date()

        switch mode {
        case .link(let url, _):
            let payload = ShareTextComposer.composeLink(url: url, note: note)
            await saveText(payload, capturedAt: capturedAt)
        case .text:
            guard let payload = ShareTextComposer.composeText(text) else { return }
            await saveText(payload, capturedAt: capturedAt)
        case .files:
            await saveFiles(capturedAt: capturedAt)
        case .empty:
            return
        }
    }

    /// 取消并清理临时文件。
    func cancel() {
        guard !isSaving else { return }
        cleanupSessionFolder()
        onCancel?()
    }

    // MARK: - 上传实现

    private func saveText(_ payload: String, capturedAt: Date) async {
        phase = .saving(done: 0, total: 1)
        do {
            _ = try await textSender.send(
                text: payload,
                capturedAt: capturedAt,
                idempotencyKey: textIdempotencyKey
            )
            await finishSuccess(count: 1)
        } catch {
            handleSaveError(error)
        }
    }

    private func saveFiles(capturedAt: Date) async {
        let pending = files
        let total = savedCountSoFar + pending.count
        let caption = note.trimmingCharacters(in: .whitespacesAndNewlines)
        let useOriginal = originalPhotos

        for item in pending {
            phase = .saving(done: savedCountSoFar, total: total)
            let prepared = await ShareImageHelper.prepareForUpload(item, original: useOriginal)
            defer {
                if let temp = prepared.temporaryURL {
                    try? FileManager.default.removeItem(at: temp)
                }
            }
            do {
                _ = try await fileSender.send(
                    ShareFileUpload(
                        fileURL: prepared.url,
                        fileName: prepared.fileName,
                        mimeType: prepared.mimeType,
                        caption: caption.isEmpty ? nil : caption,
                        capturedAt: capturedAt,
                        takenAt: prepared.takenAt,
                        idempotencyKey: item.idempotencyKey
                    )
                )
                savedCountSoFar += 1
                files.removeAll { $0.id == item.id }
                removeTempFile(item.url)
                phase = .saving(done: savedCountSoFar, total: total)
            } catch {
                handleSaveError(error)
                return
            }
        }

        await finishSuccess(count: max(savedCountSoFar, 1))
    }

    private func finishSuccess(count: Int) async {
        cleanupSessionFolder()
        phase = .saved(count: count)
        try? await Task.sleep(for: .milliseconds(750))
        onComplete?()
    }

    private func handleSaveError(_ error: any Error) {
        if error is CancellationError {
            phase = .ready
            return
        }
        logger.error("分享保存失败：\(String(describing: error), privacy: .public)")
        if let apiError = error as? APIError, apiError.isUnauthorized {
            cleanupSessionFolder()
            phase = .notSignedIn(reason: "登录已失效，请打开 Cicada App 重新登录。")
            return
        }
        if let apiError = error as? APIError {
            errorMessage = ErrorMessages.message(for: apiError)
        } else {
            errorMessage = "保存失败，请稍后重试"
        }
        phase = .ready
    }

    // MARK: - 清理与配置

    private func removeTempFile(_ url: URL) {
        guard let sessionFolder else { return }
        let root = sessionFolder.standardizedFileURL.path(percentEncoded: false)
        let path = url.standardizedFileURL.path(percentEncoded: false)
        guard path.hasPrefix(root) else { return }
        try? FileManager.default.removeItem(at: url.deletingLastPathComponent())
    }

    private func cleanupSessionFolder() {
        guard let sessionFolder else { return }
        try? FileManager.default.removeItem(at: sessionFolder)
        self.sessionFolder = nil
    }

    private static func resolveMainBundleIdentifier() -> String {
        if let configured = Bundle.main.object(forInfoDictionaryKey: "CicadaMainBundleIdentifier") as? String,
            !configured.isEmpty,
            !configured.contains("$(")
        {
            return configured
        }
        if let current = Bundle.main.bundleIdentifier, current.hasSuffix(".share") {
            return String(current.dropLast(".share".count))
        }
        return "ai.cicada.sync"
    }
}
