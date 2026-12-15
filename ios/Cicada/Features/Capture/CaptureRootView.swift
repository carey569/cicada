import SwiftUI

/// 「记」的根视图（占位：时间线和输入栏由「记」的实现替换这个文件）。
struct CaptureRootView: View {
    var body: some View {
        NavigationStack {
            ContentUnavailableView(
                "记",
                systemImage: "square.and.pencil",
                description: Text("随手记录文字、链接、录音、照片和文件。即将推出。")
            )
            .navigationTitle("记")
        }
    }
}
