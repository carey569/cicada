import CicadaDomain
import SwiftUI
import UIKit

/// 「我」页的签名一节：到期时间、还剩几天、「到期前一天提醒我」。App 包里没有描述文件时不显示。
struct SigningSection: View {
    let reminder: SigningReminder
    @Environment(\.timeZone) private var timeZone
    @Environment(\.openURL) private var openURL

    var body: some View {
        if let expiry = reminder.expiry {
            Section {
                TimelineView(.everyMinute) { context in
                    Text(expiry.summary(now: context.date, in: timeZone))
                        .foregroundStyle(expiry.isUrgent(now: context.date, in: timeZone) ? .orange : .primary)
                }
                Toggle(
                    "到期前一天提醒我",
                    isOn: Binding(
                        get: { reminder.isEnabled },
                        set: { reminder.setEnabled($0, timeZone: timeZone) }
                    )
                )
                if reminder.isEnabled, reminder.notificationsDenied {
                    Button("通知权限关着，去「设置」里打开") {
                        if let url = URL(string: UIApplication.openNotificationSettingsURLString) {
                            openURL(url)
                        }
                    }
                }
            } header: {
                Text("签名")
            } footer: {
                Text(SigningExpiry.renewalHint)
            }
        }
    }
}
