import CicadaApplication
import Foundation
import Network

/// 用 `NWPathMonitor` 判断网络：只有 Wi-Fi 且不是昂贵网络（个人热点）、不是受限网络（低数据模式）才算。
final class PathNetworkStatus: NetworkStatus, Sendable {
    private let monitor = NWPathMonitor()
    private let updates: AsyncStream<Bool>

    init() {
        let (stream, continuation) = AsyncStream.makeStream(of: Bool.self, bufferingPolicy: .bufferingNewest(1))
        updates = stream
        monitor.pathUpdateHandler = { path in
            continuation.yield(Self.isUnmeteredWiFi(path))
        }
        monitor.start(queue: DispatchQueue(label: "ai.cicada.network"))
    }

    func isOnUnmeteredWiFi() async -> Bool {
        Self.isUnmeteredWiFi(monitor.currentPath)
    }

    /// 网络变化（只能有一个消费者）。
    var changes: AsyncStream<Bool> { updates }

    private static func isUnmeteredWiFi(_ path: NWPath) -> Bool {
        path.status == .satisfied && path.usesInterfaceType(.wifi) && !path.isExpensive && !path.isConstrained
    }
}
