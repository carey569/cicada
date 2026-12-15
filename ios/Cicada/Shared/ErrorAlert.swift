import CicadaAdapters
import SwiftUI

extension View {
    /// 有提示时弹出一个只有「好」的提示框；关掉后把 `message` 置回 nil。
    ///
    /// 出错时用 `ErrorMessages.message(for: error)` 得到提示；401 不用提示（会自动回到登录页）。
    func errorAlert(_ message: Binding<String?>, title: String = "提示") -> some View {
        alert(
            title,
            isPresented: Binding(
                get: { message.wrappedValue != nil },
                set: { if !$0 { message.wrappedValue = nil } }
            )
        ) {
            Button("好") { message.wrappedValue = nil }
        } message: {
            Text(message.wrappedValue ?? "")
        }
    }
}
