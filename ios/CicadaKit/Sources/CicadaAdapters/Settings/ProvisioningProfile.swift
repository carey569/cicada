import CicadaDomain
import Foundation

/// App 包里的描述文件 `embedded.mobileprovision`（用 Xcode 装到手机上的开发版才有；模拟器、App Store 版没有）。
///
/// 文件是 CMS 签名的数据，里面原样包着一个 XML plist：取 `<?xml` 到 `</plist>` 之间的部分解析即可，不用验签。
public struct ProvisioningProfile: Sendable, Equatable {
    /// 描述文件名（如 `iOS Team Provisioning Profile: *`）。
    public let name: String?
    /// 签名的团队（免费 Apple ID 是个人名字）。
    public let teamName: String?
    /// 签发时间。
    public let creationDate: Date?
    /// 到期时间。
    public let expirationDate: Date

    /// 创建。
    public init(name: String?, teamName: String?, creationDate: Date?, expirationDate: Date) {
        self.name = name
        self.teamName = teamName
        self.creationDate = creationDate
        self.expirationDate = expirationDate
    }

    /// 签名到期时间。
    public var expiry: SigningExpiry { SigningExpiry(expiresAt: expirationDate) }

    /// 读 App 包里的描述文件；没有或读不出来时为 nil。
    public static func load(from bundle: Bundle) -> ProvisioningProfile? {
        guard let url = bundle.url(forResource: "embedded", withExtension: "mobileprovision") else { return nil }
        return load(contentsOf: url)
    }

    /// 读某个描述文件；没有或读不出来时为 nil。
    public static func load(contentsOf url: URL) -> ProvisioningProfile? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return parse(data)
    }

    /// 从描述文件的内容里取出 plist 解析；找不到 plist 或没有 `ExpirationDate` 时为 nil。
    public static func parse(_ data: Data) -> ProvisioningProfile? {
        guard let start = data.range(of: Data("<?xml".utf8)),
            let end = data.range(of: Data("</plist>".utf8), in: start.lowerBound..<data.endIndex)
        else { return nil }
        let xml = data.subdata(in: start.lowerBound..<end.upperBound)
        guard
            let plist = try? PropertyListSerialization.propertyList(from: xml, format: nil) as? [String: Any],
            let expirationDate = plist["ExpirationDate"] as? Date
        else { return nil }
        return ProvisioningProfile(
            name: plist["Name"] as? String,
            teamName: plist["TeamName"] as? String,
            creationDate: plist["CreationDate"] as? Date,
            expirationDate: expirationDate
        )
    }
}
