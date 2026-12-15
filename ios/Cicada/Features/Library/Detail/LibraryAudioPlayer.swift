import AVFoundation
import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Observation
import SwiftUI
import os

/// 录音播放：先把原文件下载到本机，再用 `AVAudioPlayer` 播放，可以拖动进度。
@MainActor
@Observable
final class LibraryAudioPlayer {
    /// 状态。
    enum State: Equatable {
        /// 还没下载。
        case idle
        /// 正在下载。
        case downloading
        /// 可以播放。
        case ready
        /// 下载或打开失败。
        case failed(String)
    }

    private(set) var state: State = .idle
    private(set) var isPlaying = false
    /// 当前位置（秒）。拖动时是手指的位置。
    private(set) var position: TimeInterval = 0
    /// 总时长（秒）；下载前用服务器给的时长。
    private(set) var duration: TimeInterval

    @ObservationIgnored private var player: AVAudioPlayer?
    @ObservationIgnored private var ticker: Task<Void, Never>?
    @ObservationIgnored private var isScrubbing = false
    @ObservationIgnored private var activatedSession = false
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada", category: "library")

    init(knownDuration: TimeInterval?) {
        duration = knownDuration ?? 0
    }

    /// 播放 / 暂停；第一次点时先下载。
    func toggle(recordId: String, file: RecordFile) {
        if let player {
            if player.isPlaying { pause() } else { play() }
            return
        }
        guard state != .downloading else { return }
        state = .downloading
        Task {
            do {
                let url = try await LibraryFileStore.shared.localFile(recordId: recordId, file: file)
                let player = try AVAudioPlayer(contentsOf: url)
                player.prepareToPlay()
                self.player = player
                duration = player.duration
                state = .ready
                play()
            } catch is CancellationError {
                state = .idle
            } catch let error as APIError {
                state = ErrorMessages.shouldPresent(error) ? .failed(ErrorMessages.message(for: error)) : .idle
            } catch {
                logger.error("打开录音失败：\(String(describing: error), privacy: .public)")
                state = .failed("录音打不开")
            }
        }
    }

    /// 拖动进度条。
    func scrub(to value: TimeInterval) {
        position = min(max(value, 0), duration)
        if !isScrubbing {
            player?.currentTime = position
        }
    }

    /// 开始或结束拖动；结束时跳到松手的位置。
    func setScrubbing(_ scrubbing: Bool) {
        isScrubbing = scrubbing
        if !scrubbing {
            player?.currentTime = position
        }
    }

    /// 离开页面：停止播放，交还音频会话。
    func stop() {
        player?.pause()
        isPlaying = false
        ticker?.cancel()
        ticker = nil
        deactivateSession()
    }

    private func play() {
        guard let player else { return }
        activateSession()
        if player.currentTime >= player.duration - 0.05 {
            player.currentTime = 0
        }
        player.play()
        isPlaying = player.isPlaying
        startTicker()
    }

    private func pause() {
        player?.pause()
        isPlaying = false
        ticker?.cancel()
        ticker = nil
    }

    /// 播放时每 0.25 秒更新一次位置；播完时停下。
    private func startTicker() {
        ticker?.cancel()
        ticker = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    try await Task.sleep(for: .milliseconds(250))
                } catch {
                    return
                }
                guard let self, let player = self.player else { return }
                if !self.isScrubbing {
                    self.position = player.currentTime
                }
                if !player.isPlaying {
                    self.isPlaying = false
                    if player.currentTime == 0 { self.position = 0 }
                    return
                }
            }
        }
    }

    /// 播放用的音频会话：正在录音（「记」用 `playAndRecord`）时不改，免得打断录音。
    private func activateSession() {
        let session = AVAudioSession.sharedInstance()
        do {
            if session.category != .playAndRecord {
                try session.setCategory(.playback, mode: .spokenAudio)
                activatedSession = true
            }
            try session.setActive(true)
        } catch {
            logger.error("打开音频会话失败：\(String(describing: error), privacy: .public)")
        }
    }

    private func deactivateSession() {
        guard activatedSession else { return }
        activatedSession = false
        let session = AVAudioSession.sharedInstance()
        guard session.category == .playback else { return }
        do {
            try session.setActive(false, options: .notifyOthersOnDeactivation)
        } catch {
            logger.notice("关闭音频会话失败：\(String(describing: error), privacy: .public)")
        }
    }
}

/// 录音播放条：播放 / 暂停、进度条、时间。
struct LibraryAudioPlayerView: View {
    let recordId: String
    let file: RecordFile
    @State private var player: LibraryAudioPlayer

    init(recordId: String, file: RecordFile, knownDuration: TimeInterval?) {
        self.recordId = recordId
        self.file = file
        _player = State(initialValue: LibraryAudioPlayer(knownDuration: knownDuration))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 12) {
                Button {
                    player.toggle(recordId: recordId, file: file)
                } label: {
                    ZStack {
                        if player.state == .downloading {
                            ProgressView()
                        } else {
                            Image(systemName: player.isPlaying ? "pause.circle.fill" : "play.circle.fill")
                                .font(.system(size: 40))
                                .symbolRenderingMode(.hierarchical)
                        }
                    }
                    .frame(width: 44, height: 44)
                }
                .buttonStyle(.borderless)
                .accessibilityLabel(player.isPlaying ? "暂停" : "播放")

                VStack(spacing: 2) {
                    Slider(
                        value: Binding(get: { player.position }, set: { player.scrub(to: $0) }),
                        in: 0...max(player.duration, 0.1),
                        onEditingChanged: { player.setScrubbing($0) }
                    )
                    .disabled(player.state != .ready)
                    .accessibilityLabel("播放进度")
                    .accessibilityValue(LibraryFormat.duration(player.position))
                    HStack {
                        Text(LibraryFormat.duration(player.position))
                        Spacer()
                        Text(LibraryFormat.duration(player.duration))
                    }
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(.secondary)
                }
            }
            if case .failed(let message) = player.state {
                Text(message)
                    .font(.footnote)
                    .foregroundStyle(.red)
            }
        }
        .padding(.vertical, 4)
        .onDisappear { player.stop() }
    }
}
