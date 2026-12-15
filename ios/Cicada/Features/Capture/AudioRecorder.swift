import AVFoundation
import CicadaDomain
import Foundation
import Observation
import os

/// 录好的一段音频（临时文件，入队时移进待上传目录）。
struct Recording: Sendable {
    /// 临时文件（AAC，`.m4a`）。
    let url: URL
    /// 时长（秒）。
    let duration: TimeInterval
    /// 开始录音的时间。
    let startedAt: Date
}

/// 录音为什么停了（自动保存时提示用）。
enum RecordingStop: Sendable {
    /// 用户点「完成」。
    case user
    /// 到了 20 分钟。
    case limit
    /// 来电等打断。
    case interruption
    /// 退出登录。
    case sessionEnded
}

/// 录音（`AVAudioRecorder`，AAC 单声道 `.m4a`）。
///
/// 点一下开始，「完成 / 取消」；不到 1 秒的丢弃；19 分钟提示，20 分钟自动保存。
/// 锁屏、切到后台继续录（`UIBackgroundModes` 里有 `audio`）；来电等打断时自动保存已录的部分。
@MainActor
@Observable
final class AudioRecorder {
    /// 状态。
    enum State: Equatable {
        /// 没在录。
        case idle
        /// 正在请求麦克风权限、准备开始。
        case preparing
        /// 录音中。
        case recording
    }

    /// 当前状态。
    private(set) var state: State = .idle
    /// 已经录了多久（秒）。
    private(set) var elapsed: TimeInterval = 0

    /// 自动停下（20 分钟、打断、退出登录）时交出录音；不到 1 秒的不交。
    @ObservationIgnored var onAutoStop: ((Recording, RecordingStop) -> Void)?
    /// 提示（「还剩 1 分钟」、出错）。
    @ObservationIgnored var onNotice: ((String) -> Void)?
    /// 没有麦克风权限。
    @ObservationIgnored var onPermissionDenied: (() -> Void)?

    @ObservationIgnored private var recorder: AVAudioRecorder?
    @ObservationIgnored private var delegate: RecorderDelegate?
    @ObservationIgnored private var startedAt: Date?
    @ObservationIgnored private var ticker: Task<Void, Never>?
    @ObservationIgnored private var warned = false
    @ObservationIgnored private var attempt = 0
    @ObservationIgnored private var interruptionObserver: (any NSObjectProtocol)?
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada", category: "recorder")

    /// 正在录或正在准备（这时只显示录音条，保证随时能停下来）。
    var isActive: Bool { state != .idle }

    /// 开始录音。第一次会请求麦克风权限。
    func start() async {
        guard state == .idle else { return }
        attempt += 1
        let current = attempt
        state = .preparing
        let granted = await AVAudioApplication.requestRecordPermission()
        // 等权限期间点了「取消」。
        guard attempt == current, state == .preparing else { return }
        guard granted else {
            state = .idle
            onPermissionDenied?()
            return
        }
        do {
            try begin()
        } catch {
            logger.error("开始录音失败：\(String(describing: error), privacy: .public)")
            cleanUp(deleteFile: true)
            onNotice?("无法开始录音")
        }
    }

    /// 「完成」：停下并交出录音；不到 1 秒的丢弃，返回 nil。
    func finish() -> Recording? {
        guard state == .recording else {
            cancel()
            return nil
        }
        return collect()
    }

    /// 「取消」：丢掉录音（还在等权限时放弃这次录音）。
    func cancel() {
        attempt += 1
        recorder?.stop()
        cleanUp(deleteFile: true)
    }

    /// 退出登录时：录着的自动保存。
    func stopForSessionEnd() {
        switch state {
        case .recording: autoStop(.sessionEnded)
        case .preparing: cancel()
        case .idle: break
        }
    }

    // MARK: - 内部

    private func begin() throws {
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.record, mode: .default)
        try session.setActive(true)
        let url = FileManager.default.temporaryDirectory.appending(
            path: "recording-\(UUID().uuidString).m4a", directoryHint: .notDirectory)
        let settings: [String: Any] = [
            AVFormatIDKey: kAudioFormatMPEG4AAC,
            AVSampleRateKey: 44_100,
            AVNumberOfChannelsKey: 1,
            AVEncoderBitRateKey: 64_000,
            AVEncoderAudioQualityKey: AVAudioQuality.high.rawValue,
        ]
        let recorder = try AVAudioRecorder(url: url, settings: settings)
        let current = attempt
        let delegate = RecorderDelegate { [weak self] in
            Task { @MainActor in self?.recorderStoppedByItself(attempt: current) }
        }
        recorder.delegate = delegate
        // 到 20 分钟系统自己停下（计时器在后台可能被推迟），停下后由代理通知。
        guard recorder.record(forDuration: RecordingLimits.maximumDuration) else {
            throw RecorderError.couldNotStart
        }
        self.recorder = recorder
        self.delegate = delegate
        startedAt = Date()
        elapsed = 0
        warned = false
        state = .recording
        observeInterruptions()
        startTicker()
        logger.info("开始录音")
    }

    /// 停下，交出录音（不到 1 秒的删掉，返回 nil）。
    private func collect() -> Recording? {
        guard let recorder, let startedAt else {
            cleanUp(deleteFile: false)
            return nil
        }
        // currentTime 在 stop() 之后归零，先取；系统自己停下后也是 0，这时按钟表时间算。
        let recorded = recorder.currentTime
        let duration =
            recorded > 0 ? recorded : min(Date().timeIntervalSince(startedAt), RecordingLimits.maximumDuration)
        let url = recorder.url
        self.recorder = nil
        recorder.stop()
        cleanUp(deleteFile: false)
        guard duration >= RecordingLimits.minimumDuration else {
            try? FileManager.default.removeItem(at: url)
            return nil
        }
        logger.info("录音 \(Int(duration)) 秒")
        return Recording(url: url, duration: duration, startedAt: startedAt)
    }

    private func autoStop(_ reason: RecordingStop) {
        guard state == .recording, let recording = collect() else { return }
        onAutoStop?(recording, reason)
    }

    /// 录音器自己停下了（到 20 分钟，或被系统停止）。
    private func recorderStoppedByItself(attempt current: Int) {
        guard attempt == current, recorder != nil else { return }
        autoStop(.limit)
    }

    private func handleInterruption() {
        guard state == .recording else { return }
        logger.notice("录音被打断，自动保存")
        autoStop(.interruption)
    }

    private func startTicker() {
        ticker?.cancel()
        ticker = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(250))
                self?.tick()
            }
        }
    }

    private func tick() {
        guard state == .recording, let recorder, let startedAt else { return }
        elapsed = recorder.isRecording ? recorder.currentTime : Date().timeIntervalSince(startedAt)
        if elapsed >= RecordingLimits.maximumDuration {
            autoStop(.limit)
        } else if elapsed >= RecordingLimits.warningDuration, !warned {
            warned = true
            onNotice?("还剩 1 分钟")
        }
    }

    private func observeInterruptions() {
        guard interruptionObserver == nil else { return }
        interruptionObserver = NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification,
            object: AVAudioSession.sharedInstance(),
            queue: .main
        ) { [weak self] notification in
            guard let raw = notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
                AVAudioSession.InterruptionType(rawValue: raw) == .began
            else { return }
            MainActor.assumeIsolated { self?.handleInterruption() }
        }
    }

    private func cleanUp(deleteFile: Bool) {
        if deleteFile, let recorder {
            recorder.deleteRecording()
        }
        recorder = nil
        delegate = nil
        startedAt = nil
        ticker?.cancel()
        ticker = nil
        elapsed = 0
        state = .idle
        if let interruptionObserver {
            NotificationCenter.default.removeObserver(interruptionObserver)
        }
        interruptionObserver = nil
        do {
            try AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        } catch {
            logger.notice("关闭音频会话失败：\(String(describing: error), privacy: .public)")
        }
    }
}

/// 录音出错。
enum RecorderError: Error {
    /// `record()` 返回 false。
    case couldNotStart
}

/// 录音器的代理：录音器自己停下时通知（不在主线程调用）。
private final class RecorderDelegate: NSObject, AVAudioRecorderDelegate, Sendable {
    private let onStop: @Sendable () -> Void

    init(onStop: @escaping @Sendable () -> Void) {
        self.onStop = onStop
    }

    func audioRecorderDidFinishRecording(_ recorder: AVAudioRecorder, successfully flag: Bool) {
        onStop()
    }

    func audioRecorderEncodeErrorDidOccur(_ recorder: AVAudioRecorder, error: (any Error)?) {
        onStop()
    }
}
