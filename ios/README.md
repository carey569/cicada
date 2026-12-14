# Cicada 同步（iOS）

把 iPhone 相册里的图片在 Wi-Fi 下自动上传原图到 Cicada。设计见 [iPhone 相册自动同步](../docs/design/2026-12-14-ios-photo-sync-design.md)。

只装在自己的手机上，用免费 Apple ID 签名，不上架。

## 目录

| 位置 | 内容 |
|---|---|
| `project.yml` | XcodeGen 工程定义；生成的 `CicadaSync.xcodeproj` 不提交 |
| `Config/` | 构建配置；`Local.xcconfig`（不提交）放本机的开发者团队和 bundle id 前缀 |
| `CicadaSyncKit/` | Swift Package：`CicadaSyncDomain`（同步项状态机、重试、同步条件）→ `CicadaSyncApplication`（`SyncEngine` 和端口）→ `CicadaSyncAdapters`（SQLite 队列、HTTP 客户端、key 计算、上传请求和响应归类）。依赖只能向内 |
| `CicadaSync/` | App：PhotoKit、后台上传、网络、钥匙串、后台任务（`Adapters/`），界面（`UI/`），组合根 `AppEnvironment.swift` |

## 常用命令

命令都在 `ios/` 下执行。这台 Mac 的命令行默认指向 Command Line Tools，先指定 Xcode：

```sh
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
```

| 用途 | 命令 |
|---|---|
| 生成工程 | `xcodegen generate`（改了 `project.yml` 或增删文件后重新生成） |
| 单元测试 | `cd CicadaSyncKit && swift test`（在 macOS 上跑，不需要模拟器） |
| 编译检查 | `xcodebuild -project CicadaSync.xcodeproj -scheme CicadaSync -sdk iphoneos -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build` |
| 格式化 | `xcrun swift-format format -i -r CicadaSyncKit CicadaSync` |
| 格式检查 | `xcrun swift-format lint --strict -r CicadaSyncKit CicadaSync`（规则在 `.swift-format`） |

## 装到 iPhone（免费 Apple ID）

第一次：

1. Xcode → Settings → Accounts，用自己的 Apple ID 登录，会出现一个「Personal Team」。
2. `cp Config/Local.xcconfig.example Config/Local.xcconfig`，填上：
   - `DEVELOPMENT_TEAM`：个人团队的 Team ID（在 Accounts 里选中团队可以看到，或在 Xcode 的 Signing & Capabilities 里选一次团队后从工程设置里抄）。
   - `CICADA_BUNDLE_ID_PREFIX`：自己的反向域名，比如 `com.yourname.cicada`。免费账号的 bundle id 必须全球唯一。
3. `xcodegen generate`，用 Xcode 打开 `CicadaSync.xcodeproj`。
4. 用数据线把 iPhone 连到 Mac，iPhone 上点「信任这台电脑」。
5. iPhone：设置 → 隐私与安全性 → 开发者模式 → 打开，按提示重启。
6. Xcode 顶部选自己的 iPhone，点运行（⌘R）。
7. 第一次会提示「不受信任的开发者」：iPhone 设置 → 通用 → VPN 与设备管理 → 选自己的 Apple ID → 信任。再运行一次。

之后：

- **免费签名 7 天后失效**：App 打不开，后台同步也会停。把手机连上 Mac（或在 Xcode → Window → Devices and Simulators 里勾选「Connect via network」后在同一个 Wi-Fi 下），重新运行一次即可，同步进度和登录状态都会保留。
- 免费账号同时最多装 3 个自己签名的 App。
- 设置 → 通用 → 后台 App 刷新 要开着，否则系统不会安排后台同步。
- 超过 3 天没有同步时（比如签名过期了），服务器会推送「Cicada 同步停了」提醒，网页「我」页的设备列表里也会提示。

## 第一次试用

1. 打开 App → 登录：服务器默认 `https://cicada.agentai.ac.cn`，密码是网页版的登录密码。设备令牌只能上传照片，可以在网页「我」页撤销。
2. 先打开「调试 → 只同步最近 20 张」，再打开「自动同步」，允许访问**所有照片**。
3. 连着 Wi-Fi 点「现在同步」，到网页版「库」里确认照片、拍摄时间都对。
4. 没问题后关掉调试开关，开始补传历史照片。点「现在同步」后切到后台也会继续，系统会显示进度；没传完的会在夜里充电时由系统安排继续。

## 什么时候同步

iOS 不让 App 一直在后台运行，同步只在这些时候发生：

| 时机 | 做什么 |
|---|---|
| 打开 App、网络变成 Wi-Fi | 扫描新照片，导出原图交给系统上传 |
| 点「现在同步」 | 用 `BGContinuedProcessingTask` 在后台继续导出，直到全部传完或被系统、用户停止 |
| 后台刷新（`BGAppRefreshTask`） | 系统偶尔唤醒约 30 秒，增量扫描并交几张上传 |
| 后台处理（`BGProcessingTask`） | 一般在夜里充电、连着 Wi-Fi 时运行，一直导出直到系统叫停 |
| 系统后台上传 | 已经交出去的上传由系统继续传，只走 Wi-Fi，App 被挂起也不影响 |

在多任务界面把 App 划掉后，系统不再给它后台时间，直到再次打开。
