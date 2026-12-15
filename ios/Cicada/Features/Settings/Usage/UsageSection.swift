import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Observation
import SwiftUI

/// 本月用量的状态（`GET /usage-stats?month=YYYY-MM`）。
@MainActor
@Observable
final class UsageModel {
    /// 状态。
    enum State: Equatable {
        /// 第一次加载中。
        case loading
        /// 加载好了。
        case loaded(UsageStats)
        /// 加载失败，带提示。
        case failed(String)
    }

    private(set) var state = State.loading

    @ObservationIgnored private let gateway: any UsageStatsGateway

    init(gateway: any UsageStatsGateway) {
        self.gateway = gateway
    }

    /// 加载或刷新当月（按用户时区算）。已经有数据时刷新失败保留原来的。
    func load(in timeZone: TimeZone) async {
        do {
            state = .loaded(try await gateway.usageStats(month: DisplayDate.monthKey(Date(), in: timeZone)))
        } catch {
            guard ErrorMessages.shouldPresent(error) else { return }
            if case .loaded = state { return }
            state = .failed(ErrorMessages.message(for: error))
        }
    }
}

/// 「我」页的本月用量一节：模型费用、缓存命中、语音转写、各角色的模型状态（和网页版一致）。
struct UsageSection: View {
    let model: UsageModel
    @Environment(\.timeZone) private var timeZone

    var body: some View {
        Section {
            switch model.state {
            case .loading:
                ProgressView()
                    .frame(maxWidth: .infinity)
            case .failed(let message):
                VStack(alignment: .leading, spacing: 8) {
                    Text(message)
                        .foregroundStyle(.secondary)
                    Button("重试") {
                        Task { await model.load(in: timeZone) }
                    }
                    .buttonStyle(.borderless)
                }
            case .loaded(let stats):
                LabeledContent("模型费用", value: stats.totalCostText)
                if let cacheHit = stats.cacheHitText {
                    LabeledContent("缓存命中", value: cacheHit)
                }
                if let speech = stats.speech {
                    LabeledContent("语音转写", value: speech.text)
                }
                ForEach(stats.modelStatus, id: \.role) { status in
                    LabeledContent(status.role) {
                        VStack(alignment: .trailing, spacing: 2) {
                            Text(status.modelName)
                            if let problem = status.problem {
                                Text(problem)
                                    .font(.footnote)
                                    .foregroundStyle(.orange)
                            }
                        }
                    }
                }
            }
        } header: {
            Text(header)
        }
    }

    private var header: String {
        let month =
            if case .loaded(let stats) = model.state {
                stats.monthLabel
            } else {
                UsageText.monthLabel(DisplayDate.monthKey(Date(), in: timeZone))
            }
        return "本月用量（\(month)）"
    }
}
