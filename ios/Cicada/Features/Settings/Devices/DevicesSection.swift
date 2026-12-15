import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Observation
import SwiftUI

/// 设备列表的状态和操作（`GET /devices`、`DELETE /devices/{id}`）。
@MainActor
@Observable
final class DevicesModel {
    /// 列表的状态。
    enum State: Equatable {
        /// 第一次加载中。
        case loading
        /// 加载好了（本机在最前面）。
        case loaded([Device])
        /// 加载失败，带提示。
        case failed(String)
    }

    private(set) var state = State.loading
    /// 正在撤销的设备。
    private(set) var revoking: Set<String> = []
    /// 撤销失败等要弹出的提示。
    var message: String?

    @ObservationIgnored private let gateway: any DevicesGateway

    init(gateway: any DevicesGateway) {
        self.gateway = gateway
    }

    /// 加载或刷新。已经有列表时刷新失败不清掉列表，只在出错时提示。
    func load() async {
        do {
            state = .loaded(Device.displayOrder(try await gateway.devices()))
        } catch {
            guard ErrorMessages.shouldPresent(error) else { return }
            if case .loaded = state {
                message = ErrorMessages.message(for: error)
            } else {
                state = .failed(ErrorMessages.message(for: error))
            }
        }
    }

    /// 撤销一台设备（不是本机），然后刷新列表。
    func revoke(_ device: Device) async {
        guard !device.isCurrent, !revoking.contains(device.id) else { return }
        revoking.insert(device.id)
        defer { revoking.remove(device.id) }
        do {
            try await gateway.revoke(deviceId: device.id)
            if case .loaded(let devices) = state {
                state = .loaded(devices.filter { $0.id != device.id })
            }
        } catch {
            if ErrorMessages.shouldPresent(error) {
                message = ErrorMessages.message(for: error)
            }
        }
        await load()
    }
}

/// 「我」页的设备一节：用设备令牌登录过的 iPhone App，标出本机，可以撤销其它设备。
struct DevicesSection: View {
    let model: DevicesModel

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
                        Task { await model.load() }
                    }
                    .buttonStyle(.borderless)
                }
            case .loaded(let devices):
                if devices.isEmpty {
                    Text("还没有登录过的设备。")
                        .foregroundStyle(.secondary)
                }
                ForEach(devices) { device in
                    DeviceRow(device: device, isRevoking: model.revoking.contains(device.id)) {
                        Task { await model.revoke(device) }
                    }
                }
            }
        } header: {
            Text("设备")
        } footer: {
            Text("用登录密码登录过的 iPhone App。撤销后那台设备要重新登录；这台手机要退出请用上面的「退出登录」。")
        }
    }
}

/// 一台设备：名字、本机、权限、最近使用、同步状态；不是本机的可以撤销（先确认）。
private struct DeviceRow: View {
    let device: Device
    let isRevoking: Bool
    let onRevoke: () -> Void
    @Environment(\.timeZone) private var timeZone
    @State private var confirming = false

    var body: some View {
        let now = Date()
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(device.name)
                    if device.isCurrent {
                        Text("本机")
                            .font(.caption2.weight(.semibold))
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .foregroundStyle(.tint)
                            .background(.tint.opacity(0.15), in: Capsule())
                    }
                    Text(device.scope.label)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Text(device.usageText(now: now, in: timeZone))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                Text(device.syncText(now: now, in: timeZone))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                if let warning = device.idleWarning(now: now) {
                    Text(warning)
                        .font(.subheadline)
                        .foregroundStyle(.orange)
                }
            }
            Spacer(minLength: 0)
            if !device.isCurrent {
                if isRevoking {
                    ProgressView()
                } else {
                    Button("撤销", role: .destructive) { confirming = true }
                        .buttonStyle(.borderless)
                        .accessibilityLabel("撤销 \(device.name)")
                        .confirmationDialog(
                            "撤销「\(device.name)」？", isPresented: $confirming, titleVisibility: .visible
                        ) {
                            Button("撤销", role: .destructive, action: onRevoke)
                        } message: {
                            Text("撤销后这台设备要在 App 里重新登录。已经同步的照片和记录不受影响。")
                        }
                }
            }
        }
        .accessibilityElement(children: .contain)
    }
}
