// swift-tools-version: 6.2
// CicadaKit：相册同步的领域规则、用例和不依赖 UIKit / Photos 的适配器。
// 依赖方向只能是 Adapters → Application → Domain，靠下面的 target 依赖关系保证。

import PackageDescription

let package = Package(
    name: "CicadaKit",
    platforms: [.iOS(.v26), .macOS(.v26)],
    products: [
        .library(name: "CicadaDomain", targets: ["CicadaDomain"]),
        .library(name: "CicadaApplication", targets: ["CicadaApplication"]),
        .library(name: "CicadaAdapters", targets: ["CicadaAdapters"]),
    ],
    targets: [
        .target(name: "CicadaDomain"),
        .target(name: "CicadaApplication", dependencies: ["CicadaDomain"]),
        .target(
            name: "CicadaAdapters",
            dependencies: ["CicadaApplication", "CicadaDomain"],
            linkerSettings: [.linkedLibrary("sqlite3")]
        ),
        .testTarget(name: "CicadaDomainTests", dependencies: ["CicadaDomain"]),
        .testTarget(
            name: "CicadaApplicationTests",
            dependencies: ["CicadaApplication", "CicadaDomain"]
        ),
        .testTarget(
            name: "CicadaAdaptersTests",
            dependencies: ["CicadaAdapters", "CicadaApplication", "CicadaDomain"]
        ),
    ],
    swiftLanguageModes: [.v6]
)
