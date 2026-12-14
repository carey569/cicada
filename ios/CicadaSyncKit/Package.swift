// swift-tools-version: 6.2
// CicadaSyncKit：相册同步的领域规则、用例和不依赖 UIKit / Photos 的适配器。
// 依赖方向只能是 Adapters → Application → Domain，靠下面的 target 依赖关系保证。

import PackageDescription

let package = Package(
    name: "CicadaSyncKit",
    platforms: [.iOS(.v26), .macOS(.v26)],
    products: [
        .library(name: "CicadaSyncDomain", targets: ["CicadaSyncDomain"]),
        .library(name: "CicadaSyncApplication", targets: ["CicadaSyncApplication"]),
        .library(name: "CicadaSyncAdapters", targets: ["CicadaSyncAdapters"]),
    ],
    targets: [
        .target(name: "CicadaSyncDomain"),
        .target(name: "CicadaSyncApplication", dependencies: ["CicadaSyncDomain"]),
        .target(
            name: "CicadaSyncAdapters",
            dependencies: ["CicadaSyncApplication", "CicadaSyncDomain"],
            linkerSettings: [.linkedLibrary("sqlite3")]
        ),
        .testTarget(name: "CicadaSyncDomainTests", dependencies: ["CicadaSyncDomain"]),
        .testTarget(
            name: "CicadaSyncApplicationTests",
            dependencies: ["CicadaSyncApplication", "CicadaSyncDomain"]
        ),
        .testTarget(
            name: "CicadaSyncAdaptersTests",
            dependencies: ["CicadaSyncAdapters", "CicadaSyncApplication", "CicadaSyncDomain"]
        ),
    ],
    swiftLanguageModes: [.v6]
)
