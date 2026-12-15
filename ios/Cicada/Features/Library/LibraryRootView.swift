import SwiftUI

/// 「库」的根视图（占位：列表、搜索、筛选、详情、相册由「库」的实现替换这个文件）。
struct LibraryRootView: View {
    var body: some View {
        NavigationStack {
            ContentUnavailableView(
                "库",
                systemImage: "books.vertical",
                description: Text("搜索和浏览所有记录、相册。即将推出。")
            )
            .navigationTitle("库")
        }
    }
}
