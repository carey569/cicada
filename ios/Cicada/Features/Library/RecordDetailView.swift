import SwiftUI

/// 一条记录的详情页（占位：由「库」的实现替换这个文件，保留 `init(recordId:)`）。
///
/// 「记」的时间线和「库」的列表都推到这个页面：在 `NavigationStack` 里
/// `navigationDestination(for: RecordRoute.self) { RecordDetailView(recordId: $0.recordId) }`。
struct RecordDetailView: View {
    let recordId: String

    var body: some View {
        ContentUnavailableView("记录详情", systemImage: "doc.text", description: Text("即将推出。"))
            .navigationTitle("详情")
    }
}

/// 推到记录详情页的导航值。
struct RecordRoute: Hashable {
    let recordId: String
}
