import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation
import UIKit
import os

/// 导出全部数据的状态和操作：输入密码 → 下载 zip（显示进度，可以取消）→ 存到「文件」或分享。
///
/// 下载期间申请一点后台时间：中途切到别的 App 时还能继续一会儿，时间到了就取消。
@MainActor
@Observable
final class ExportModel {
    /// 进行到哪一步。
    enum Phase: Equatable {
        /// 输入密码。
        case idle
        /// 导出中；收到响应前（服务器还在打包）进度为 nil。
        case exporting(ExportProgress?)
        /// 下载好了。
        case finished(ExportedArchive)
    }

    /// 导出的文件放在这里（临时目录，关掉导出页、退出登录时删掉）。
    static let directory = URL.temporaryDirectory.appending(path: "Exports", directoryHint: .isDirectory)

    /// 密码。
    var password = ""
    private(set) var phase = Phase.idle
    /// 表单里的错误提示（密码不正确等）。
    private(set) var error: String?
    /// 上一次被取消了。
    private(set) var wasCancelled = false
    /// 已经存到「文件」。
    private(set) var savedToFiles = false

    @ObservationIgnored private let exporter: any DataExporter
    @ObservationIgnored private var task: Task<Void, Never>?
    @ObservationIgnored private var backgroundTask = UIBackgroundTaskIdentifier.invalid
    /// 每次开始或重置加一；旧的导出（已取消）晚到的结果和进度按它丢掉。
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada", category: "export")

    init(exporter: any DataExporter) {
        self.exporter = exporter
    }

    /// 正在导出。
    var isExporting: Bool {
        if case .exporting = phase { return true }
        return false
    }

    /// 可以开始：输了密码、没在导出。
    var canStart: Bool { !password.isEmpty && !isExporting }

    /// 开始导出。
    func start() {
        guard canStart else { return }
        error = nil
        wasCancelled = false
        savedToFiles = false
        phase = .exporting(nil)
        Self.removeFiles()
        generation += 1
        let password = password
        let generation = generation
        beginBackgroundTime()
        task = Task { await run(password: password, generation: generation) }
    }

    /// 取消导出（没在导出时什么都不做）。
    func cancel() {
        task?.cancel()
    }

    /// 存到「文件」成功（文件已经被移走）。
    func didSaveToFiles() {
        savedToFiles = true
    }

    /// 关掉导出页：取消没下完的，删掉文件，回到输入密码。
    func reset() {
        cancel()
        generation += 1
        task = nil
        endBackgroundTime()
        Self.removeFiles()
        password = ""
        phase = .idle
        error = nil
        wasCancelled = false
        savedToFiles = false
    }

    /// 删掉导出的文件。
    static func removeFiles() {
        try? FileManager.default.removeItem(at: directory)
    }

    private func run(password: String, generation: Int) async {
        let result: Result<ExportedArchive, any Error>
        do {
            result = .success(
                try await exporter.export(password: password, into: Self.directory) { progress in
                    // 导出期间模型本来就被这个任务持有，强引用没关系。
                    Task { @MainActor in self.update(progress, generation: generation) }
                })
        } catch {
            result = .failure(error)
        }
        // 已经重置过（关掉了导出页）：结果不要了。
        guard generation == self.generation else { return }
        task = nil
        endBackgroundTime()
        finish(result)
    }

    private func finish(_ result: Result<ExportedArchive, any Error>) {
        do {
            let archive = try result.get()
            password = ""
            phase = .finished(archive)
            logger.info("导出完成：\(archive.byteCount) 字节")
        } catch is CancellationError {
            wasCancelled = true
            phase = .idle
        } catch let apiError as APIError where apiError.code == APIErrorCode.loginFailed {
            error = "密码不正确"
            phase = .idle
        } catch DataExportError.storageFailed {
            error = "存不下导出的文件，看看手机的存储空间够不够"
            phase = .idle
        } catch {
            // 401（令牌失效）会自动回到登录页，不用提示。
            if ErrorMessages.shouldPresent(error) {
                self.error = ErrorMessages.message(for: error)
            }
            phase = .idle
        }
    }

    private func update(_ progress: ExportProgress, generation: Int) {
        // 进度是从别的线程转过来的，可能在结束之后才到。
        guard generation == self.generation, isExporting else { return }
        phase = .exporting(progress)
    }

    private func beginBackgroundTime() {
        endBackgroundTime()
        backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "导出全部数据") { [weak self] in
            MainActor.assumeIsolated {
                self?.logger.notice("后台时间用完，取消导出")
                self?.cancel()
                self?.endBackgroundTime()
            }
        }
    }

    private func endBackgroundTime() {
        guard backgroundTask != .invalid else { return }
        UIApplication.shared.endBackgroundTask(backgroundTask)
        backgroundTask = .invalid
    }
}
