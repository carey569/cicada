import SwiftUI
import UIKit

/// 「我」页的提醒通知一节：本机提醒通知开关、已排条数、权限跳转、测试通知。
struct ReminderNotificationSection: View {
    let notifications: ReminderNotificationCenter
    var onResult: ((String) -> Void)?

    @Environment(\.openURL) private var openURL
    @State private var errorMessage: String?

    var body: some View {
        Section {
            Toggle(
                "在这台手机发提醒通知",
                isOn: Binding(
                    get: { notifications.isEnabled },
                    set: { notifications.setEnabled($0) }
                )
            )

            if notifications.isEnabled {
                if notifications.notificationsDenied {
                    Button("通知权限关着，去「设置」里打开") {
                        if let url = URL(string: UIApplication.openNotificationSettingsURLString) {
                            openURL(url)
                        }
                    }
                } else {
                    LabeledContent("已排待响通知", value: "\(notifications.scheduledCount) 条")
                    Button {
                        Task {
                            if let error = await notifications.sendTestNotification() {
                                errorMessage = error
                            } else {
                                onResult?("测试通知将在 1 秒后弹出")
                            }
                        }
                    } label: {
                        HStack {
                            Text("发送测试通知")
                            if notifications.isSendingTest {
                                Spacer()
                                ProgressView()
                            }
                        }
                    }
                    .disabled(notifications.isSendingTest)
                }
            }
        } header: {
            Text("提醒通知")
        } footer: {
            Text("通过 iOS 本地通知到点提醒，长按通知可直接点「完成」或「推迟」。在电脑或网页新建的提醒会在打开 App 或后台刷新时同步过来；与网页版的推送开关各自独立。")
        }
        .errorAlert($errorMessage)
    }
}
