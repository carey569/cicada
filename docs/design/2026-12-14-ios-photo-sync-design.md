# iPhone 相册自动同步：原生 iOS App

- 作者：Claude Code（根据 2026-12-14 的需求澄清起草）
- 创建日期：2026-12-14
- 最后更新：2026-12-14（评审结论见 §8）
- 状态：已定稿

手机相册里的图片在 Wi-Fi 下自动同步到 Cicada，每张成为一条图片记录。图片记录的模型和流水线见[记录与检索](2026-12-07-records-detailed-design.md)，相册整理见[照片相册](2026-12-11-photo-albums-design.md)，登录和会话见[身份与安全](2026-12-07-identity-security-detailed-design.md)。

## 1. 需求

已经和用户确认的：

| 项 | 决定 |
|---|---|
| 做什么 | 手机相册里的图片在有 Wi-Fi 时自动上传到 Cicada，存原图；和手动上传的照片一样识别、能搜能问、参与相册整理 |
| 开关 | 可以随时打开、关闭 |
| 实现方式 | 原生 iOS App，用免费 Apple ID 签名，只装在自己的 iPhone 上，不上架 |
| 历史照片 | 也补传 |
| 哪些图片 | 全部图片：相机照片、截图、从别的 App 保存的图片；不含视频 |

为什么不在网页版（PWA）里做：iOS 上的网页应用读不了相册（只能由用户手动选照片），不能在后台运行（Safari 不支持 Background Sync），也拿不到当前连的是 Wi-Fi 还是蜂窝网络。

默认做法（评审时可以改）：

- **只走 Wi-Fi**。个人热点和低数据模式下也不传：iOS 把蜂窝网络和个人热点都算作「昂贵网络」。
- **原图**：上传 iPhone 里的原始文件（大多是 HEIC），不转码、不压缩。EXIF（含拍摄时间和定位）原样存在服务器上；发给模型前照旧重新编码，去掉 EXIF（`adapters/media/images.py`）。
- **编辑过的照片**传编辑后的版本，和相册里看到的一致；同步之后再编辑的不重传。
- **实况照片**只传静态图；视频和 ProRAW（DNG）不传。
- **删除**：手机上删了照片，Cicada 里不删；在 Cicada 里删了一张同步来的照片，以后也不会再传上来。
- **历史照片从新到旧补传**。识别避开 DeepSeek 的高峰时段（工作日 9–12 点、14–18 点，见 `config/models.yaml` 的 `peak_schedules`），省一半费用；新拍的照片随到随识别。
- **「库」的记录列表默认不显示自动同步的照片**，否则几千张照片会把文字记录淹没。在「图片」筛选、相册、搜索和问答里照常能找到。
- **关闭开关**：App 停止扫描，取消排队中的上传；已经上传的照片保留。

## 2. 能做到什么程度

iOS 不让第三方 App 一直在后台运行，同步只在下面这些时候发生：

| 时机 | 做什么 |
|---|---|
| 打开 App | 立刻扫描新照片，导出原图、排队上传 |
| 系统安排的后台处理任务（`BGProcessingTask`） | 一般在夜里充电、连着 Wi-Fi、手机空闲时运行几分钟，处理一批导出。历史照片主要靠它补传 |
| 后台刷新（`BGAppRefreshTask`） | 白天偶尔被系统唤醒约 30 秒，检查新照片，排几张上传 |
| 系统后台上传（background `URLSession`） | 已经排队的上传由系统接管，App 退到后台甚至被系统结束后仍会继续传，只走 Wi-Fi |

所以新拍的照片通常当天夜里，或下次打开 App 时同步，不保证几分钟内就到。在多任务界面把 App 划掉后，系统不再给它后台时间，直到再次打开。

免费签名的限制：

- 用免费 Apple ID 签名的 App **7 天后失效**，打不开，后台任务也会停。需要把 iPhone 连到 Mac（或在同一个 Wi-Fi 下无线调试），用 Xcode 重新安装一次；同步进度会保留。
- 免费账号最多同时安装 3 个自签名 App。
- 第一次安装时，要在 iPhone 上打开「开发者模式」，并在设置里信任开发者证书。

如果 iCloud 照片开着「优化 iPhone 储存空间」，很多原图只存在 iCloud 里，导出时要先从 iCloud 下载（同样只在 Wi-Fi 下进行）。

## 3. 整体流程

```
iPhone                                         家里的 Cicada
──────                                         ────────────
PhotoKit 扫描 → 本地队列（SQLite）
   ↓ 只在 Wi-Fi 下
导出原图到 App 的缓存目录
   ↓
系统后台上传（只走 Wi-Fi）
   PUT /api/v1/photo-sync/assets/{key}  ───→  存文件（按 sha256 去重）→ 建图片记录（origin=photo_sync）
                                              → 识别任务入队（新照片立即，历史照片避开高峰）
上传成功 → 删除缓存、标记完成                  → 夜里整理相册
```

### 3.1 设备令牌（identity）

App 不用网页的 Cookie，而是用单独的设备令牌：

- **登录**：在 App 里输入服务器地址（默认 `https://cicada.agentai.ac.cn`）和登录密码，调用 `POST /api/v1/devices`（`{password, name}`），返回一个令牌，只返回这一次。失败次数限制和网页登录共用。
- **存储**：服务器只存令牌的 sha256。新表 `device_tokens(id, name, token_hash, scope, created_at, last_used_at, revoked_at)`。
- **权限**：`scope = photo_sync`，只能调用 `/api/v1/photo-sync/*`，不能读记录，也不能问答。请求头为 `Authorization: Bearer <令牌>`。
- **撤销**：网页「我」页新增「设备」一节，列出设备和最后使用时间，可以逐个撤销；「让所有设备下线」也会撤销全部设备令牌。
- **App 里**把令牌存进钥匙串，可访问性设为 `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`，这样后台任务也能读到。

### 3.1.1 同步停了的提醒

签名过期（免费签名 7 天、付费 1 年）、App 在多任务界面被划掉之后，同步会悄悄停掉。服务器发现后提醒（2026-12-14 用户确认）：

- App 每次同步只要条件满足（开关开着、在 Wi-Fi 下），就至少联系服务器一次；没有新照片要查询时，用空的 lookup 报到。设备令牌记下最后联系时间（最多每小时写一次库）。
- worker 每天 10:00（用户时区）检查一次（`identity.alert_idle_devices`）：有效的设备超过 3 天没联系，就推送「Cicada 同步停了」到所有开启了通知的设备，点开进「我」页；一直没恢复时每 3 天再提醒一次；恢复后再停下来，满 3 天就提醒。推送没送达时不记提醒时间，第二天再试。
- 网页「我」页的设备列表里，超过 3 天没同步的设备显示原因提示。

### 3.2 同步接口（records）

| 接口 | 说明 |
|---|---|
| `POST /api/v1/photo-sync/lookup` | 请求体 `{keys: [...]}`，一次最多 500 个，返回服务器上已经有的 key（已经同步过的，或在 Cicada 里删掉的）。App 重装后本地队列没了，靠它避免重复导出和上传 |
| `PUT /api/v1/photo-sync/assets/{key}` | 请求体是原图的字节。请求头：`Content-Type`（`image/heic`、`image/jpeg` 等）；`X-Cicada-Taken-At`（拍摄时间，RFC 3339，取 `PHAsset.creationDate`）；`X-Cicada-File-Name`（原文件名，URL 编码）；`X-Cicada-Backfill: 1`（历史照片才带）。返回 201 表示新建，200 表示已经有了，200 且 `skipped` 表示在 Cicada 里删过 |

- **为什么用 PUT 加原始字节，而不用现有的 multipart 上传**：系统后台上传只能从文件发送，用原始字节最简单；key 放在路径里，重复提交天然只算一次。
- **`key` 怎么算**：`PHAsset.localIdentifier` 的 sha256 取前 32 个十六进制字符。标识符里有 `/`，而且不想把手机内部的标识直接写进 URL。记录的幂等键为 `photo-sync:{key}`。
- **换手机后不重复**：从备份恢复到新手机后 `localIdentifier` 会变；如果同一个文件（sha256 相同）已经有一条未删除的记录，就当作已经同步过，不再新建记录。
- **新记录**：`kind=image`、`origin=photo_sync`；`taken_at` 取请求头，没有时从 EXIF 读；`captured_at` 是上传时间。存文件、去重、写记录、入队、写事件都复用现有的上传用例。
- **识别任务的优先级**：手动上传 > 新同步的照片 > 历史照片。历史照片的 `run_after` 如果落在高峰时段，就推到这个时段结束。
- **上限**沿用现有的：单个文件 50 MB、5000 万像素。

### 3.3 HEIC 支持

iPhone 拍的照片默认是 HEIC，服务器现在不接收这种格式（`domain/model.py` 只认 JPEG、PNG、WebP、GIF）。

- 加依赖 `pillow-heif`，注册成 Pillow 插件。识别前的预处理、缩略图、dHash、读 EXIF 就都能直接打开 HEIC。
- 记录详情页的原图：iPhone 上的 Safari 能直接显示 HEIC，电脑上的 Chrome 不能。新增 `GET /api/v1/records/{id}/preview`：HEIC 返回转好的 JPEG（长边 2048 像素，缓存起来），其它格式直接返回原文件。下载仍然给原文件。
- 网页「记」页上传照片时也一并接收 HEIC。

### 3.4 相册整理

同步来的照片和手动上传的一样，参与夜里的相册整理。整理一次最多处理 600 张（`albums_max_photos_per_run`）。补传几千张历史照片时，一轮处理完如果还有没整理的，就避开高峰接着排下一轮，直到全部整理完。

### 3.5 「库」列表

记录列表默认排除 `origin=photo_sync`，类型筛选选「图片」时才包含。搜索结果、问答和相册都不受影响。

### 3.6 备份改成增量

现在每天把全部文件打成一个包，保留 14 天（`deploy/scripts/backup.sh`）。原图多了以后，几十 GB 乘以 14 份会把磁盘占满。

- 文件按 sha256 存放，写入后不再改变，适合增量备份：每天只把新文件复制到备份目录的 `files/` 下（用 rsync，不同步删除）。已经清理掉的文件，等过了保留期再从备份里删。
- 数据库照旧每天全量导出（体积很小）。
- 复制到 `D:\CicadaBackups` 的那一份也改成增量。
- 磁盘：D 盘现在剩 176 GB。原图加一份备份要占两倍空间，开始补传前先按相册总大小估算一下。

## 4. iOS App

### 4.1 界面

只有一个页面：

- **连接**：服务器地址，登录状态（例如「已连接 · Carey 的 iPhone」，或者「登录」按钮）。
- **「自动同步」开关**。
- **状态**：已同步 N 张 / 共 M 张；当前是等待 Wi-Fi、正在同步还是已暂停；最近一次同步的时间；失败的张数（点开可以看原因、重试）。
- **「现在同步」按钮**。
- **首次打开的引导**：申请相册的「完全访问」权限。只授权部分照片时，就只同步授权的那些。

### 4.2 结构

放在新目录 `ios/` 下：SwiftUI，最低支持 iOS 26，Swift 6。项目文件用 XcodeGen 从 `project.yml` 生成，生成的 `.xcodeproj` 不提交。分层沿用后端的思路：

| 层 | 内容 |
|---|---|
| Domain | `SyncItem`：状态 pending → exporting → uploading → done / skipped / failed，带重试次数和退避；同步策略：什么时候可以导出（开关开着、在 Wi-Fi 下、缓存没超上限） |
| App | `SyncEngine`：扫描、排队、导出、交给上传、处理上传结果。端口：`PhotoLibrary`、`Uploader`、`SyncStore`、`NetworkStatus`、`CicadaAPI`、`TokenStore` |
| Adapters | PhotoKit（扫描和导出）、background `URLSession`、SQLite（本地队列）、`NWPathMonitor`、钥匙串 |
| UI | SwiftUI 页面和 ViewModel |

### 4.3 扫描

- **第一次**：`PHAsset.fetchAssets(with: .image, …)` 按创建时间从新到旧取全部照片，写进本地队列。这一步只存标识符和创建时间，不读图片。每 500 个调用一次 lookup，去掉服务器上已经有的。
- **之后**：用 `PHPhotoLibrary.fetchPersistentChanges(since:)` 取上次以来新增的照片，变更令牌存在本地。令牌失效时（比如系统重建了照片库），退回全量扫描加 lookup。
- **相册里删掉的照片**：从队列里移除，前提是还没上传。

### 4.4 导出与上传

- **只在 Wi-Fi 下导出**：`NWPathMonitor` 显示当前用的是 Wi-Fi，并且不是昂贵网络或受限网络。
- **导出**：`PHAssetResourceManager.writeData(for:toFile:options:)`，设置 `isNetworkAccessAllowed = true`，存在 iCloud 里的原图会先下载。编辑过的照片取 `.fullSizePhoto`，否则取 `.photo`。只处理 HEIC、JPEG、PNG、GIF、WebP，其它格式标记为 skipped。
- **缓存上限**：缓存目录里已导出、还没上传完的文件最多 50 个或 1 GB，满了就等上传腾出空间再导出。
- **上传**：用 background `URLSession`（`allowsCellularAccess = false`、`allowsExpensiveNetworkAccess = false`、`allowsConstrainedNetworkAccess = false`），`uploadTask(with:fromFile:)` 发 PUT。按结果处理：

  | 结果 | 处理 |
  |---|---|
  | 成功，或返回 skipped | 删掉缓存文件，标记完成 |
  | 4xx（格式不支持、文件太大） | 标记 skipped，记下原因 |
  | 5xx 或网络错误 | 退避重试，最多 5 次，之后标记 failed |
  | 401 | 暂停同步，提示重新登录 |

- **接回后台结果**：在 `application(_:handleEventsForBackgroundURLSession:completionHandler:)` 里接收系统在后台传完的结果。

### 4.5 后台任务

- **`BGProcessingTask`**（`requiresNetworkConnectivity = true`）：每次运行时持续导出、排上传，直到系统要求结束。在 expirationHandler 里停下并保存进度，结束前预约下一次。
- **`BGAppRefreshTask`**：做一次增量扫描，再导出少量照片。
- **关闭开关时**：取消这两类任务的预约，并用 `getAllTasks` 取消排队中的上传。

### 4.6 测试与检查

- Domain 和 App 两层用 Swift Testing 加假的端口实现写单元测试，在模拟器上跑（`xcodebuild test`）。
- 格式化和检查用 Xcode 自带的 `swift format`。
- PhotoKit 和后台任务只能在真机上验证。先打开调试开关「只同步最近 20 张」跑通，再放开全部。

## 5. 代码位置

后端：

| 位置 | 内容 |
|---|---|
| `identity` | 设备令牌。domain：`DeviceToken`；app：`IssueDeviceToken`、`VerifyDeviceToken`、`ListDevices`、`RevokeDevice`；adapters：表 `device_tokens`、路由 `/api/v1/devices`；鉴权依赖支持 Bearer 设备令牌，并检查 scope |
| `records` | `RecordOrigin.PHOTO_SYNC`；app：`SyncPhoto`、`LookupSyncedPhotos`；路由 `adapters/api/photo_sync.py`；HEIC 支持（`adapters/media`）；`preview` 接口；记录列表默认排除；识别任务的优先级和避开高峰 |
| `deploy/scripts/backup.sh` | 改成增量备份 |

前端：「我」页加「设备」一节；记录详情页的图片改用 `/preview`；「记」页接收 HEIC；库列表的筛选。

iOS：新目录 `ios/`，在 AGENTS.md 里登记目录、命令和 Swift 编码要点。

## 6. 实施顺序

1. **后端**：HEIC、设备令牌、同步接口、优先级、库列表、预览。测试通过后部署。
2. **备份**：改成增量，在家里的服务器上验证一次备份和恢复。
3. **iOS App**：先在模拟器上跑单元测试，再连 iPhone 安装，先只同步最近 20 张来验证。
4. **放开历史补传**：观察第一晚的同步数量、识别费用和磁盘占用。

## 7. 验收

- 打开开关、连着 Wi-Fi 时新拍一张照片，打开 App 后 1 分钟内出现在 Cicada 里：拍摄时间正确，HEIC 原图可以下载，电脑浏览器能看到预览。
- 切到蜂窝网络后不导出、不上传；切回 Wi-Fi 后继续。
- 关闭开关后，排队中的上传被取消，也不再上传新照片。
- 重装 App 并重新登录后，不会重复上传已经同步过的照片。
- 在 Cicada 里删掉一张同步来的照片，之后它不会再被传上来。
- 补传历史照片期间，手动记录的内容照常在几秒内识别完。
- 在网页「我」页撤销设备后，App 提示重新登录。
- 后端、前端的检查和测试全部通过；iOS 的单元测试通过。

## 8. 评审结论（2026-12-14）

| 问题 | 回答 | 影响 |
|---|---|---|
| 相册有多少 | 约 5000 张、30 GB | 原图加一份增量备份约 60 GB，D 盘剩 176 GB，放得下。补传按每张约 0.005 元算，识别费用约 25 元，避开高峰后更少 |
| iPhone 系统版本 | iOS 27 | 最低支持版本定为 iOS 26。点「开始补传」时用 iOS 26 新增的 `BGContinuedProcessingTask`：切到后台后继续导出和上传，系统显示进度 |
| 库列表默认不显示同步来的照片 | 同意 | 按 §3.5 实现 |
| 历史照片避开高峰识别 | 同意 | 按 §3.2 实现 |

风险：家里电脑的 C、D、E、F 都是同一块 1 TB 固态硬盘上的分区，`D:\CicadaBackups` 和数据在同一块盘上，防不了硬盘损坏。以后可以加一块移动硬盘，或者用 `backup.sh` 已经支持的 rclone 异地备份；这次不做。

## 9. 以后可以评估

- iOS 26.1 新增的 `PHAssetResourceUploadJob`（通过 `com.apple.photos.background-upload` 扩展，由系统负责从 iCloud 下载并上传原图，可以禁止走昂贵网络）。可能比现在的方案更省电、更稳，但很可能需要特殊 entitlement，免费账号未必能用；这次没有采用。
