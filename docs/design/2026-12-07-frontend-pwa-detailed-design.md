# 前端 PWA 详细设计

- 作者：Claude Code（根据需求讨论起草）
- 创建日期：2026-12-07
- 最后更新：2026-12-14（原图上传接收 HEIC）
- 状态：评审中

对应总方案 [§4.1、§4.2、§4.4（SSE 事件）、§4.5](2026-12-07-cicada-design.md)。共用约定见 [详细设计索引](2026-12-07-detailed-design-index.md)，分层和依赖规则见 [前端架构规范](../standards/2026-12-07-frontend-architecture.md)，写法见 [TypeScript 编码规范](../standards/2026-12-07-typescript-coding-standards.md)。本文路径都相对 `frontend/`。

**包含**：路由与布局、六个页面、六个功能模块、统一请求层与 SSE 客户端、录音拍照上传、离线暂存、问答页渲染、PWA 与推送订阅、主题与适配、依赖和测试。

**不包含**：接口的服务端行为（见 [记录与检索](2026-12-07-records-detailed-design.md)、[问答 agent](2026-12-07-assistant-agent-detailed-design.md)、[提醒与推送](2026-12-07-reminders-notifications-detailed-design.md)）；CSRF 请求头的具体名称和取值、登录限流规则（见 [鉴权与安全](2026-12-07-identity-security-detailed-design.md)）；Caddy 对静态文件和 Service Worker 的缓存头（见 [部署与运维](2026-12-07-deployment-detailed-design.md)）；脚手架生成和 lint 接入步骤（见 [前端脚手架接入清单](../guides/2026-12-07-frontend-scaffold-checklist.md)）。

---

## 1. 路由与布局

### 1.1 路由表

路由集中在 `src/app/router.tsx`，页面懒加载（`React.lazy` + `Suspense`），页面组件从各功能的 `index.ts` 引入。

| 路径 | 页面组件 | 功能模块 | 需要登录 | 说明 |
|---|---|---|---|---|
| `/login` | `LoginPage` | auth | 否 | 支持 `?next=` 登录后跳回 |
| `/` | `CapturePage` | capture | 是 | 默认首页「记」 |
| `/chat` | `ChatPage` | chat | 是 | 新对话；顶部「历史」打开会话列表抽屉 |
| `/chat/:conversationId` | `ChatPage` | chat | 是 | 已有会话 |
| `/reminders` | `ReminderListPage` | reminders | 是 | |
| `/reminders/new` | `ReminderEditPage` | reminders | 是 | |
| `/reminders/:reminderId` | `ReminderDetailPage` | reminders | 是 | 推送通知的 `url` 指向这里（共用约定第 7 节） |
| `/reminders/:reminderId/edit` | `ReminderEditPage` | reminders | 是 | |
| `/library` | `RecordListPage` | library | 是 | 筛选条件全部放在 URL 查询参数里 |
| `/library/albums` | `AlbumListPage` | library | 是 | 照片相册，「库」页右上角进入（[照片相册设计](2026-12-11-photo-albums-design.md)） |
| `/library/albums/:albumId` | `AlbumDetailPage` | library | 是 | 改名、移出照片、解散 |
| `/library/:recordId` | `RecordDetailPage` | library | 是 | 回答里的引用 `[#id]` 链接到这里 |
| `/settings` | `SettingsPage` | settings | 是 | 「我」 |
| `*` | `NotFoundPage` | shared/ui | — | |

路由库用 React Router（版本以安装时为准）。

### 1.2 布局

```
┌──────────────────────────────┐
│ 顶栏（页面标题 / 操作按钮）     │
├──────────────────────────────┤
│                              │
│        页面内容（可滚动）       │
│                              │
├──────────────────────────────┤
│  记     问    提醒    库    我  │  ← AppTabBar，固定在底部
└──────────────────────────────┘
```

- `src/app/layouts/AppLayout.tsx`：顶栏插槽 + `<Outlet />` + `AppTabBar`。除 `/login` 外所有页面都在它下面。
- `AppTabBar` 是 `<nav aria-label="主导航">`，五个 `NavLink`，按路径前缀高亮（`/` 只在精确匹配时高亮），当前项带 `aria-current="page"`。
- 底部留出 `env(safe-area-inset-bottom)`；页面高度用 `100dvh`，避免移动端地址栏伸缩时跳动。
- 顶部常驻两个全局提示：离线条（`navigator.onLine` 为 false 时显示「离线中，记录会在联网后上传」）和新版本提示（§8.4）。

### 1.3 登录守卫

`src/app/guards.tsx` 的 `RequireAuth`：

1. 用 `useSession()`（auth 模块，查询键 `['auth', 'me']`）请求 `GET /api/v1/auth/me`。
2. 加载中显示全屏 `Loading`；返回 401 时跳到 `/login?next=<当前路径>`；其它错误显示 `ErrorState`（带重试），不误跳登录页。
3. 通过后渲染子路由。

另外，请求层在任何请求遇到 401 时调用 `app/providers.tsx` 注册的处理函数（§3.1），统一跳登录页，处理 Cookie 中途过期的情况。

### 1.4 错误边界

- 每个路由配置 `errorElement: <RouteErrorPage />`，渲染错误只影响当前页，底部导航仍可用。
- `src/main.tsx` 外层再包一个顶级错误边界，兜住布局本身的错误，提供「重新加载」按钮。
- `RouteErrorPage` 使用 `shared/ui/ErrorState`，显示用户提示和 `requestId`（如果错误是 `ApiError`）。

---

## 2. 页面设计

每页都要处理加载、空、错误三种状态，统一用 `shared/ui` 的 `Loading`、`Empty`、`ErrorState`。

### 2.1 登录

```
┌──────────────────────────────┐
│                              │
│            Cicada            │
│                              │
│  密码  [____________________] │
│                              │
│  [           登 录          ] │
│                              │
│  密码不正确                    │  ← 错误提示
└──────────────────────────────┘
```

- 只有密码一个输入框（单用户），`type="password"`、`autocomplete="current-password"`，自动聚焦，回车提交。
- 提交中按钮禁用并显示进度。
- `LOGIN_FAILED`：「密码不正确」；`LOGIN_THROTTLED`：「尝试次数太多，请稍后再试」；`PASSWORD_NOT_SET`：「还没有设置密码，请在服务器上运行 cicada set-password」。
- 成功后让 `['auth', 'me']` 失效并跳到 `next`（只接受站内路径，防开放跳转），默认 `/`。

### 2.2 记（首页）

```
┌──────────────────────────────┐
│ 记                  ⇡ 待上传 2 │  ← 有本机待上传记录时显示
├──────────────────────────────┤
│ ┌──────────────────────────┐ │
│ │ 想到什么，写下来…          │ │
│ │                          │ │
│ └──────────────────────────┘ │
│  🔗 将保存为链接                │  ← 输入内容是单个链接时出现
│ [🎤 点击录音] [📷] [📎]  [保存] │
├──────────────────────────────┤
│ 今天                          │
│ ⇡ 14:05 文字  明天交周报…  待上传 │
│ ● 14:02 文字  明天上午九点开会…  │
│   ⏰ 已设提醒 明天 09:00 [撤销]  │
│ ◌ 13:40 链接  处理中…          │
│ ✕ 11:15 语音  转写失败   [重试] │
│ 昨天                          │
│ ● 22:31 图片  白板照片：Q1 计划  │
│          [加载更多]            │
├──────────────────────────────┤
│  记     问    提醒    库    我  │
└──────────────────────────────┘
```

交互：

- **文字**：输入框自动增高（最多约 8 行后内部滚动）。草稿每 500 ms 存一次 `localStorage`（键 `cicada.capture.draft`），保存成功后清空，App 被杀掉也不丢字。桌面端 `Ctrl/⌘ + Enter` 保存；移动端回车换行，点「保存」提交。
- **链接识别**：去掉首尾空白后整段是一个 `http(s)://` 链接时，显示「将保存为链接」提示；真正的类型判断由后端做（`POST /api/v1/records` 对纯链接自动判为 link），前端只是提示。
- **语音**：点一下「点击录音」开始，详见 §5.1。从请求麦克风权限起，按钮区域就换成录音条：`● 00:42  [取消] [完成]`。
- **拍照 / 文件**：`📷` 打开相机（`accept="image/*" capture="environment"`），`📎` 打开文件选择，可以一次多选照片或文件（§5.2）。选中后弹出一个底部面板，可附一段文字说明，再点「保存」；多选时每个文件存成一条记录，说明加到每一条上。
- **保存**：所有记录都先写进本机离线队列，再立即尝试上传（§5.4）。时间线顶部马上出现一条「待上传 / 上传中」的本地条目，上传成功后被服务端条目替换。
- **时间线**：按天分组，最新在上。每条显示类型图标、时间、标题（没有标题时用正文前 40 字）、状态：
  - `pending` / `processing`：「处理中…」；
  - `ready`：正常显示；
  - `failed`：「处理失败」+「重试」（`POST /api/v1/records/{id}/retry`）；
  - 本地条目：「待上传」「上传中 37%」「上传失败 [重试] [删除]」。
- **识别出的提醒**：记录加工时创建的提醒显示为条目下的卡片「⏰ 已设提醒 明天 09:00 [撤销]」。撤销调用 reminders 模块公开的 `useCancelReminder`。这一项依赖记录接口返回「由该记录创建的提醒」，见文末待定问题 Q2。
- 点条目进入 `/library/:recordId`。

状态：

- 加载：时间线骨架屏；输入区不受影响，加载失败时也能继续记。
- 空：「还没有记录。写点什么，或者点「点击录音」说几句。」
- 错误：时间线位置显示 `ErrorState` + 重试；输入区照常可用。
- 处理中的记录状态更新见 §4.2 的刷新规则。

### 2.3 问

```
┌──────────────────────────────┐
│ ☰ 历史      上周跑步情况    ＋ │
├──────────────────────────────┤
│                我上周跑了几次？ │
│                              │
│ 🔍 正在检索记录：跑步 ✓         │
│ 你上周跑了 3 次 [#123] [#130]，│
│ 合计 15 公里……                  │
│ ┌ 📝 跑步 5 公里 · 12/01 ─────┐ │
│ └─────────────────────────────┘ │
│ ┌ ⏰ 已设提醒 周五 19:00 ───────┐ │
│ └─────────────────────────────┘ │
├──────────────────────────────┤
│ [问点什么…              ] [发送]│  ← 生成中变为 [停止]
├──────────────────────────────┤
│  记     问    提醒    库    我  │
└──────────────────────────────┘
```

- **确认卡片**（2026-12-10 增加，`ApprovalCard`）：收到 `approval` 事件时，在工具状态下面显示「搜索词里可能有个人信息，要把它发给联网搜索吗？」、完整的搜索词（个人信息用 `<mark>` 标出），以及「类别：片段」列表和【不允许】【允许】两个按钮；点了调用 `POST .../approvals/{callId}`，之后显示结果（已允许 / 没有发送 / 超时没有确认）。刷新页面后从会话详情的 `pendingApprovals` 恢复卡片；已经过期时提示「这个确认已经处理过或已经过期」。
- **新对话**：`/chat` 打开时是空白对话。第一次发送时先 `POST /api/v1/conversations` 拿到 ID，`navigate('/chat/:id', { replace: true })`，再发消息。`＋` 开始新对话。
- **历史**：`☰` 打开抽屉，列出会话（标题、最后更新时间），分页加载。
- **发送**：桌面端回车发送、`Shift + Enter` 换行；移动端点「发送」。发送后输入框清空，用户消息立即上屏。
- **流式输出**：见 §6。生成中「发送」变成「停止」。
- **引用**：回答中的 `[#123]` 渲染成可点的小标签，点击进入 `/library/123`；本轮收到的 `citation` 事件在回答下方渲染成记录卡片（同一记录只出现一次）。
- **工具状态**：`tool_start` 显示一行「🔍 正在检索记录：跑步」，`tool_end` 后变成 ✓ 或 ✕。
- **提醒卡片**：收到 `reminder` 事件时在回答下方显示提醒卡片，点击进入提醒详情。
- **思考中**：收到 `thinking` 且还没有文字时显示「思考中…」动画。

状态：

- 加载（打开已有会话）：消息骨架屏。
- 空：显示 3 个示例问题按钮（如「我最近记了哪些想法？」「明天早上 8 点提醒我跑步」），点击即填入输入框。
- 错误：会话加载失败显示 `ErrorState`；某一轮失败时，在该轮回答位置显示错误提示 +「重试」（重新发送同一条用户消息）。

### 2.4 提醒

```
┌──────────────────────────────┐
│ 提醒                     ＋新建 │
├──────────────────────────────┤
│ 🔔 开启推送才能按时收到提醒 [开启]│  ← 未订阅推送时显示
│ 待处理                         │
│ 🔔 19:00 给妈妈打电话  [✓][推迟] │  ← 已推送、未完成
│ 即将到来                       │
│ ⏰ 明天 09:00 交周报            │
│ ⏰ 12/12 14:00 体检             │
│ 重复                           │
│ 🔁 每周一 08:30 例会 · 下次 12/08│
│ ▸ 已完成（12）                  │
├──────────────────────────────┤
│  记     问    提醒    库    我  │
└──────────────────────────────┘
```

- **分组**：待处理（`fired`）→ 即将到来（`active` 且不重复，按触发时间升序）→ 重复（`active` 且有 `rrule`）→ 已完成（`done`，默认折叠，最近 30 天）。错过的提醒如何表示以提醒文档为准（待定问题 Q3），前端预留「已错过」分组。
- **列表行操作**：「✓」完成；「推迟」打开底部面板：10 分钟后 / 1 小时后 / 明天 9:00 / 选择时间。推迟的请求体以提醒文档为准。
- **新建 / 编辑**（`ReminderEditPage`）：
  - 标题（必填）、备注；
  - 时间：原生 `<input type="datetime-local">`，按用户时区理解，提交时转成带时区的 RFC 3339；
  - 重复：不重复 / 每天 / 工作日 / 每周（当天星期几）/ 每月（当天日期）/ 自定义 RRULE（高级，直接输入文本，交给后端校验）。对应 `FREQ=DAILY`、`FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR`、`FREQ=WEEKLY;BYDAY=<当天>`、`FREQ=MONTHLY;BYMONTHDAY=<当天>`；
  - 重复里的每年和农历（2026-12-10 增加）：每年（当天几月几号）/ 每月农历（当天的农历日子，如「每月农历初一」）/ 每年农历（当天的农历月日，如「每年农历三月廿九」，闰月写作 `6L`）。对应 `FREQ=YEARLY;BYMONTH=<月>;BYMONTHDAY=<日>`、`FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=<农历日>`、`FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=<农历月>;BYMONTHDAY=<农历日>`。公历 → 农历用 `features/reminders/lib/lunar.ts`，数据表 `lunar-data.ts` 由 `backend/scripts/gen_lunar_table.py` 从后端同一份数据（borax）生成，前后端换算一致；不用浏览器的 `Intl` 农历，它在 2027、2030 年等年份差一天。规则里写死的钟点（`BYHOUR=8;BYMINUTE=0`，模型常这样写）和提醒时间相同时不影响判断，保存时按所选时间重新生成规则、不再带旧钟点；认不出的规则（如「每年除夕」「每月农历初一、十五」）归为自定义，输入框下显示后端给的描述「当前规则：…」；
  - 提前提醒（2026-12-10 增加）：多选「提前 30 天 / 1 周 / 3 天 / 1 天 / 2 小时 / 30 分钟」，最多 5 个，提交 ISO 8601 时长（`P30D` 等）；对话或记录里设的其它提前量也列出来，原样保留；
  - 错误：`REMINDER_IN_PAST`「这个时间已经过了」、`REMINDER_INVALID_RRULE`「重复规则无效」，提示显示在对应字段下面。
- **详情**（`ReminderDetailPage`，也是推送点开的页面）：大号标题、触发时间、重复规则的中文描述、提前提醒（「提前 30 天、1 周」及下一次提前提醒的时间）、来源（「来自记录 #123」或「来自对话」，可点击）、大按钮「完成」「推迟」，以及「编辑」「删除」。iOS 通知没有动作按钮，用户点开通知后就在这里操作。
- **推送引导横幅**：reminders 模块从 settings 模块的 `index.ts` 引入 `PushPromptBanner`，未开启推送时显示。

状态：加载骨架屏；空：「没有提醒。在『记』或『问』里说一句『明天 9 点提醒我……』就能创建。」；错误：`ErrorState`。

### 2.5 库

列表：

```
┌──────────────────────────────┐
│ 🔍 [搜索记录…                ] │
│ [全部][文字][语音][链接][图片][文件]│
│ 时间：[不限 ▾]   标签：#跑步 ✕   │
├──────────────────────────────┤
│ 📝 跑步 5 公里           12/01 │
│    今天在滨江跑了 5 公里，配速…  │
│    #运动 #跑步                 │
│ 🔗 如何写好设计文档       11/28 │
│    文章讲了三件事……             │
│ 🎤 周会语音备忘           11/27 │
│          [加载更多]            │
├──────────────────────────────┤
│  记     问    提醒    库    我  │
└──────────────────────────────┘
```

- 搜索框防抖 300 ms，有关键词时走混合检索（`GET /api/v1/records?q=`），命中片段里的高亮由后端标出（格式以记录文档为准）。
- 筛选条件 `q`、`kind`、`tag`、`since`、`until` 全部写进 URL 查询参数，刷新和返回都能保持；列表用 `useInfiniteQuery` 按 `page` 加载，`pageSize` 固定 20。
- 标签筛选不做下拉选择：点任意记录上的标签就加上 `?tag=`，再点 ✕ 去掉。这样 MVP 不需要额外的「标签列表」接口。
- 时间筛选：不限 / 最近 7 天 / 最近 30 天 / 自定义范围。

详情（`/library/:recordId`）：

```
┌──────────────────────────────┐
│ ←                         ⋯  │  ← ⋯：删除
├──────────────────────────────┤
│ 跑步 5 公里            [编辑]   │
│ 文字 · 2026-12-01 07:40 · 已处理│
│ #运动 #跑步             [编辑]  │
│ ── 摘要 ──                     │
│ ……                             │
│ ── 原文 ──                     │
│ 今天在滨江跑了 5 公里……          │
│ ── 由此创建的提醒 ──             │
│ ⏰ 明天 09:00 交周报            │
│ [就这条记录提问]                │
└──────────────────────────────┘
```

- 按类型展示原文：文字直接显示；语音显示 `<audio controls src="/api/v1/records/{id}/file">` + 转写文字；图片显示原图（`<img src=…/file>`，点击全屏）+ 识别文字；链接显示原链接（新窗口打开，`rel="noopener noreferrer"`）+ 抽取的正文；文件显示文件名、大小、「下载」+ 抽取文字。原文件和图片走同源 Cookie 鉴权，不需要额外处理。
- 长正文默认折叠到约 30 行，「展开全部」。
- 编辑标题和标签：`PATCH /api/v1/records/{id}`，只能改这些派生字段，原文没有编辑入口。
- 删除：确认框 → `DELETE` → 返回列表，并让相关查询失效。
- `failed` 状态显示失败原因 +「重试」。
- 「就这条记录提问」：跳到 `/chat`，输入框预填「关于这条记录 [#123]：」。

状态：列表 / 详情各自的骨架屏；搜索无结果：「没有找到相关记录，换个说法试试」；`RECORD_NOT_FOUND`：「这条记录不存在或已删除」+ 返回按钮。

### 2.6 我

```
┌──────────────────────────────┐
│ 我                            │
├──────────────────────────────┤
│ 推送通知                       │
│   本设备：已开启     [关闭]     │
│   [发送测试推送]                │
│   （iOS 未添加到主屏幕时显示引导）│
│ 本月用量（12 月）               │
│   模型费用 ¥12.30 · 缓存命中 78% │
│   语音转写 3.2 小时 · ¥14.40    │
│ 外观   [跟随系统|浅色|深色]      │
│ 数据                           │
│   本机待上传 0 条               │
│   [导出全部数据]                │
│ 版本 0.1.0     [检查更新]       │
│ [退出登录]                     │
└──────────────────────────────┘
```

- 推送订阅流程见 §8.5。
- 用量来自 `GET /api/v1/usage-stats?month=YYYY-MM`，字段以模型层文档为准。总方案 §4.1 提到的「当前模型配置（只读）」需要后端提供数据，见待定问题 Q4，接口确定前先不显示这一块。
- 导出：`POST /api/v1/exports` 返回 zip，用 §3.1 的 `download()` 取回后触发浏览器保存，过程中显示进度和「取消」。数据量很大时的问题见待定问题 Q5。
- 退出登录：`POST /api/v1/auth/logout` → `queryClient.clear()` → 跳 `/login`。本机离线队列保留，下次登录后继续上传。

---

## 3. 统一请求层 `shared/api`

只有 `shared/api/client.ts` 和 `shared/api/stream.ts` 直接发网络请求（前端架构规范 2.1 节）。上传进度用 `XMLHttpRequest` 实现，也写在 `client.ts` 里，规则不变。

### 3.1 `client.ts`

职责：拼接地址、带上鉴权和 CSRF 请求头、超时与取消、解开统一响应体、把错误统一成 `ApiError`、401 回调。

```ts
// shared/api/client.ts
import { config } from '../config';
import { CSRF_HEADER, CSRF_VALUE } from './csrf';

export class ApiError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly status: number,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

interface Envelope {
  code: string;
  message: string;
  data: unknown;
  requestId?: string;
}

type Method = 'GET' | 'POST' | 'PATCH' | 'DELETE';

export interface RequestOptions {
  method?: Method;
  body?: unknown;
  query?: Record<string, string | number | undefined>;
  signal?: AbortSignal;
  timeoutMs?: number;          // 默认 15000
  idempotencyKey?: string;     // 只用于创建类请求
}

let unauthorizedHandler: (() => void) | undefined;

/** 由 app/providers.tsx 注册；Service Worker 中不注册，401 时只抛错。 */
export function setUnauthorizedHandler(handler: () => void): void {
  unauthorizedHandler = handler;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, query, signal, timeoutMs = 15_000, idempotencyKey } = options;
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (method !== 'GET') headers[CSRF_HEADER] = CSRF_VALUE;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;

  let response: Response;
  try {
    response = await fetch(buildUrl(path, query), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
      signal: withTimeout(signal, timeoutMs),
    });
  } catch (err) {
    throw toNetworkError(err, signal);   // ABORTED / TIMEOUT / NETWORK_ERROR
  }
  return unwrap<T>(response);
}

export async function unwrap<T>(response: Response): Promise<T> {
  const envelope = await parseEnvelope(response);   // 非 JSON 时构造 INTERNAL
  if (response.status === 401) unauthorizedHandler?.();
  if (!response.ok || envelope.code !== 'OK') {
    throw new ApiError(envelope.code, envelope.message, response.status, envelope.requestId);
  }
  return envelope.data as T;   // 具体类型由各功能 api.ts 的 DTO 声明；需要时在 api.ts 中用 zod 校验
}
```

- `config.apiBaseUrl` 默认空字符串（同源部署）；开发时由 Vite 代理 `/api` 到后端（§9.3）。
- **CSRF**：写请求（非 GET）带上约定的请求头，名称和取值写在 `shared/api/csrf.ts` 一处：`X-Cicada-Csrf: 1`（鉴权与安全文档）。
- **超时与取消**：调用方的 `signal` 和超时合并成一个信号。浏览器支持 `AbortSignal.any` 时直接用，不支持时手动监听两个信号再 `abort()`（兼容性以实际为准）。
- **客户端错误码**（不来自服务端，只在前端使用）：`NETWORK_ERROR`（`fetch` 抛 `TypeError`）、`TIMEOUT`、`ABORTED`、`STREAM_INTERRUPTED`（§3.2）。`ABORTED` 是用户主动取消，界面上不提示错误。
- **下载**：`download(path, { method, signal, onProgress })` 用 `fetch` 读取 `ReadableStream` 统计进度，返回 `Blob` 和文件名（取自 `Content-Disposition`）；出错时服务端返回统一响应体，按同样方式抛 `ApiError`。
- **上传**：

```ts
export interface UploadOptions {
  onProgress?: (loaded: number, total: number) => void;
  signal?: AbortSignal;
  idempotencyKey?: string;
  timeoutMs?: number;   // 默认 10 分钟；按大文件和慢网络估算
}

/** multipart 上传。fetch 不提供上传进度，这里用 XMLHttpRequest。 */
export function upload<T>(path: string, form: FormData, options: UploadOptions = {}): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', buildUrl(path));
    xhr.setRequestHeader(CSRF_HEADER, CSRF_VALUE);
    if (options.idempotencyKey) xhr.setRequestHeader('Idempotency-Key', options.idempotencyKey);
    xhr.timeout = options.timeoutMs ?? 600_000;
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) options.onProgress?.(e.loaded, e.total);
    };
    xhr.onload = () => {
      // 把 XHR 结果包装成 Response，复用 unwrap 的解包和 401 处理
      const response = new Response(xhr.responseText, {
        status: xhr.status,
        headers: { 'Content-Type': xhr.getResponseHeader('Content-Type') ?? 'application/json' },
      });
      unwrap<T>(response).then(resolve, reject);
    };
    xhr.onerror = () => reject(new ApiError('NETWORK_ERROR', '网络连接失败', 0));
    xhr.ontimeout = () => reject(new ApiError('TIMEOUT', '请求超时', 0));
    options.signal?.addEventListener('abort', () => xhr.abort());
    xhr.onabort = () => reject(new ApiError('ABORTED', '已取消', 0));
    xhr.send(form);
  });
}
```

`client.ts` 不在模块顶层访问 `window` 和 `document`，因为 Service Worker 也会引入它（§8.3）。

### 3.2 `stream.ts`：基于 fetch 的 SSE

对话接口是 `POST`，浏览器的 `EventSource` 只支持 GET，所以用 `fetch` + `ReadableStream` 自己解析。`stream.ts` 只做通用的 SSE 解析，产出「事件名 + 已解析的 JSON」；事件的业务类型和校验放在 `features/chat/api.ts`。

```ts
// shared/api/stream.ts
export interface SseMessage {
  event: string;      // 没有 event 字段时为 'message'
  data: unknown;      // data 行拼接后 JSON.parse 的结果
}

export async function* postEventStream(
  path: string,
  body: unknown,
  signal: AbortSignal,
): AsyncGenerator<SseMessage> {
  const response = await fetch(buildUrl(path), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', [CSRF_HEADER]: CSRF_VALUE },
    body: JSON.stringify(body),
    credentials: 'same-origin',
    signal,
  }).catch((err: unknown) => { throw toNetworkError(err, signal); });

  // 流开始之前的错误（参数错误、会话不存在、未登录）是普通的统一响应体
  if (!(response.headers.get('Content-Type') ?? '').startsWith('text/event-stream')) {
    await unwrap<never>(response);   // 一定抛 ApiError
  }
  if (!response.body) throw new ApiError('STREAM_INTERRUPTED', '连接中断', response.status);

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  const parser = new SseParser();
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      yield* parser.push(value);
    }
    yield* parser.flush();
  } catch (err) {
    throw toNetworkError(err, signal);   // 用户点「停止」时是 ABORTED
  } finally {
    reader.releaseLock();
  }
}
```

`SseParser` 的规则（导出供单元测试）：

- 缓冲未完成的行；按 `\n` 切行，去掉行尾的 `\r`（兼容 `\r\n`）。
- 空行表示一条消息结束；以 `:` 开头的是注释（服务端心跳），忽略。
- `event:` 设置事件名；多个 `data:` 行用 `\n` 拼接；`id:`、`retry:` 忽略（这里不做自动重连）。字段名后的第一个空格去掉。
- `data` 拼好后 `JSON.parse`，失败时抛 `ApiError('STREAM_INTERRUPTED')`。
- 中文是多字节字符，可能被切在两个数据块之间。`TextDecoderStream` 会正确处理；如果改用 `TextDecoder`，必须传 `{ stream: true }`。

**断开与取消**：

- 用户点「停止」→ `AbortController.abort()` → 读流抛 `ABORTED`，界面保留已收到的文字，标记「已停止」。之后重新拉取会话详情，以服务端会话日志为准。服务端在客户端断开后如何收尾见问答 agent 文档。
- 流正常结束但没有收到 `done` 或 `error` → `STREAM_INTERRUPTED`：提示「连接中断」，并重新拉取会话详情（服务端可能已经完成了这一轮）。
- 不做自动重连：同一轮重发会重复执行工具（例如重复创建提醒）。

### 3.3 `errors.ts`：错误码 → 用户提示

```ts
export const ERROR_MESSAGES: Record<string, string> = { /* 见下表 */ };
export function toUserMessage(err: unknown): string;  // 未登记的错误码：系统繁忙，请稍后重试（请求编号：xxx）
```

| 错误码 | 提示 |
|---|---|
| `INVALID_ARGUMENT` | 输入有误，请检查后再试 |
| `UNAUTHENTICATED` | 登录已过期，请重新登录 |
| `PERMISSION_DENIED` | 没有权限执行这个操作 |
| `NOT_FOUND` | 内容不存在或已删除 |
| `CONFLICT` | 操作冲突，请刷新后再试 |
| `INTERNAL` | 系统繁忙，请稍后重试 |
| `RECORD_NOT_FOUND` | 这条记录不存在或已删除 |
| `RECORD_NOT_RETRYABLE` | 这条记录当前不能重试 |
| `RECORD_CONTENT_IMMUTABLE` | 记录原文不能修改 |
| `FILE_TOO_LARGE` | 文件太大（不能超过 50 MB） |
| `UNSUPPORTED_MEDIA_TYPE` | 不支持这种文件格式 |
| `AUDIO_TOO_LONG` | 录音太长（不能超过 20 分钟） |
| `CONVERSATION_NOT_FOUND` | 对话不存在或已删除 |
| `MODEL_UNAVAILABLE` | 模型服务暂时不可用，请稍后再试 |
| `TURN_IN_PROGRESS` | 上一个问题还在回答中 |
| `REMINDER_NOT_FOUND` | 提醒不存在或已删除 |
| `REMINDER_IN_PAST` | 这个时间已经过了 |
| `REMINDER_INVALID_RRULE` | 重复规则无效 |
| `REMINDER_NOT_ACTIVE` | 这个提醒已经完成或取消 |
| `PUSH_SUBSCRIPTION_NOT_FOUND` | 推送订阅已失效，请重新开启 |
| `PUSH_NOT_CONFIGURED` | 服务器还没有配置推送 |
| `LOGIN_FAILED` | 密码不正确 |
| `LOGIN_THROTTLED` | 尝试次数太多，请稍后再试 |
| `PASSWORD_NOT_SET` | 还没有设置密码 |
| `CSRF_CHECK_FAILED` | 请求校验失败，请刷新页面 |
| `NETWORK_ERROR` | 网络连接失败 |
| `TIMEOUT` | 请求超时，请重试 |
| `STREAM_INTERRUPTED` | 连接中断 |

各领域文档补充错误码后，在这里同步登记。

### 3.4 `schema.ts`：由 OpenAPI 生成

- `package.json` 加脚本：`"gen:api": "openapi-typescript <后端 OpenAPI 地址> -o src/shared/api/schema.ts"`。开发时后端地址是 `http://localhost:8000` 加 OpenAPI 路径；路径以平台层文档为准（FastAPI 默认 `/openapi.json`，挂到 `/api/v1` 下时可能不同）。
- 生成的文件提交到仓库，不手改。后端接口改动后重新生成，类型检查会指出受影响的 `api.ts`。
- 各功能的 `api.ts` 用 `components['schemas']['RecordResponse']` 这类类型声明 DTO，再转换成 `model.ts` 的前端模型。统一响应体在 `client.ts` 里解开，`api.ts` 拿到的是 `data` 部分。

---

## 4. 功能模块

### 4.1 模块清单

| 模块 | 组件 | Hook | `api.ts` 函数 | 前端模型 |
|---|---|---|---|---|
| `auth` | `LoginPage`、`LoginForm` | `useSession`、`useLogin`、`useLogout` | `fetchMe`、`login`、`logout` | `Session` |
| `capture` | `CapturePage`、`CaptureComposer`、`RecordButton`、`RecordingBar`、`AttachmentSheet`、`CaptureTimeline`、`TimelineItem`、`PendingUploadItem`、`DetectedReminderCard` | `useCaptureDraft`、`useRecorder`、`useAttachments`、`useOfflineQueue`、`useCaptureTimeline`、`useRetryRecord` | `createTextRecord`、`uploadRecordFile`、`fetchRecentRecords`、`retryRecord` | `TimelineEntry`、`PendingCapture` |
| `chat` | `ChatPage`、`ConversationDrawer`、`MessageList`、`UserMessage`、`AssistantMessage`、`MarkdownAnswer`、`CitationChip`、`CitationCard`、`ToolStatusLine`、`ApprovalCard`、`ReminderCard`、`ChatComposer`、`SuggestedQuestions` | `useConversation`、`useConversationList`、`useChatStream`、`useResolveApproval`、`useCreateConversation` | `createConversation`、`fetchConversation`、`fetchConversations`、`sendMessage`（返回事件流） | `Conversation`、`ChatMessage`、`ChatEvent`、`Citation` |
| `reminders` | `ReminderListPage`、`ReminderDetailPage`、`ReminderEditPage`、`ReminderRow`、`SnoozeSheet`、`ReminderForm`、`RepeatPicker`、`AdvancePicker` | `useReminderList`、`useReminder`、`useSaveReminder`、`useCompleteReminder`、`useSnoozeReminder`、`useCancelReminder` | `fetchReminders`、`fetchReminder`、`createReminder`、`updateReminder`、`completeReminder`、`snoozeReminder`、`deleteReminder` | `Reminder`、`ReminderStatus`、`RepeatOption` |
| `library` | `RecordListPage`、`RecordDetailPage`、`AlbumListPage`、`AlbumDetailPage`、`SearchBar`、`KindFilter`、`DateRangeFilter`、`RecordListItem`、`RecordContentView`、`TagEditor`、`AlbumCard`、`AlbumPhotoGrid` | `useRecordFilters`（读写 URL 参数）、`useRecordSearch`、`useRecord`、`useUpdateRecord`、`useDeleteRecord`、`useAlbumList`、`useAlbum`、`useRenameAlbum`、`useRemoveAlbumPhoto`、`useDissolveAlbum`、`useOrganizeAlbums` | `searchRecords`、`fetchRecord`、`updateRecord`、`deleteRecord`、`fetchAlbums`、`fetchAlbum`、`renameAlbum`、`removeAlbumPhoto`、`dissolveAlbum`、`organizeAlbums` | `Record`、`RecordKind`、`RecordStatus`、`RecordFilters`、`AlbumSummary`、`AlbumDetail` |
| `settings` | `SettingsPage`、`PushSettings`、`PushPromptBanner`、`IosInstallGuide`、`UsageSummary`、`ThemeSwitch`、`ExportButton`、`AppVersion` | `usePushSubscription`、`usePushStatus`、`useUsageStats`、`useExport`、`useTheme` | `fetchVapidKey`、`createPushSubscription`、`deletePushSubscription`、`sendTestPush`、`fetchUsageStats`、`exportAll` | `PushStatus`、`UsageStats` |

对外公开（`index.ts`）：

- 各模块公开自己的页面组件。
- reminders 另外公开 `useCancelReminder`、`ReminderCard`（capture 的「撤销」和 chat 的提醒卡片会用到）。
- settings 另外公开 `PushPromptBanner`、`usePushStatus`（reminders 页的横幅会用到）。
- library 另外公开 `recordPath(id)`（chat 的引用链接会用到）。

功能内部的纯函数（录音格式协商、RRULE 与选项互转）放在 `features/<功能>/lib/`；与业务无关的工具（图片压缩、在线状态、主题）放在 `shared/lib/`。

### 4.2 前端模型（要点）

```ts
// features/library/model.ts
export type RecordKind = 'text' | 'audio' | 'link' | 'image' | 'file';
export type RecordStatus = 'pending' | 'processing' | 'ready' | 'failed';
export interface Record {
  id: string;
  kind: RecordKind;
  title: string;            // 后端无标题时由 api.ts 取正文前 40 字
  summary?: string;
  content?: string;         // 详情才有
  tags: string[];
  status: RecordStatus;
  error?: string;
  sourceUrl?: string;
  file?: { url: string; mime: string; name: string; size: number };
  createdReminders: Array<{ id: string; title: string; nextFireAt: Date | undefined }>;
  createdAt: Date;
}

// features/reminders/model.ts
export type ReminderStatus = 'active' | 'fired' | 'done' | 'cancelled';
export interface Reminder {
  id: string;
  title: string;
  note?: string;
  nextFireAt: Date | undefined;   // 已完成 / 已取消时为空
  rrule?: string;
  status: ReminderStatus;
  source: 'chat' | 'capture' | 'manual';
  sourceRecordId?: string;
}
```

`Record` 与 TypeScript 内置的 `Record<K, V>` 工具类型同名，模块内引用时用 `import type { Record as CicadaRecord }` 或改名为 `RecordItem`，实现时二选一并保持一致。

时间在 `api.ts` 中由 RFC 3339 字符串转成 `Date`；显示时按用户时区格式化（待定问题 Q6）。

### 4.3 查询键与缓存失效

| 查询键 | 内容 | 刷新规则 |
|---|---|---|
| `['auth', 'me']` | 当前会话 | 登录后失效；退出时 `queryClient.clear()` |
| `['records', 'list', params]` | 时间线和库列表（`params` 含 `q`、`kind`、`tag`、`since`、`until`） | 见下 |
| `['records', 'detail', id]` | 记录详情 | 见下 |
| `['conversations', 'list']` | 会话列表 | 每轮 `done` 后失效（标题可能是新生成的） |
| `['conversations', 'detail', id]` | 会话消息 | 每轮 `done`、`error`、停止后失效 |
| `['reminders', 'list', params]` | 提醒列表 | 提醒的任何变更后失效 `['reminders']` 前缀 |
| `['reminders', 'detail', id]` | 提醒详情 | 同上 |
| `['usage', 'monthly', month]` | 本月用量 | 打开「我」页时拉取，`staleTime` 5 分钟 |

| 操作 | 让哪些查询失效 |
|---|---|
| 离线队列上传成功一条 | `['records', 'list']` |
| 修改 / 删除 / 重试记录 | `['records', 'detail', id]`、`['records', 'list']` |
| 对话收到 `reminder` 事件 | `['reminders']` |
| 新建 / 编辑 / 完成 / 推迟 / 删除提醒 | `['reminders']`；有 `sourceRecordId` 时再加 `['records', 'detail', sourceRecordId]` |
| 撤销「识别出的提醒」 | `['reminders']`、`['records', 'list']` |
| Service Worker 通过通知按钮完成或推迟 | SW 给页面发 `{ type: 'reminders-changed' }` 消息，页面收到后让 `['reminders']` 失效 |

**处理中的记录**：列表或详情里有 `pending` / `processing` 的记录时，该查询每 3 秒刷新一次（`refetchInterval` 返回 3000），全部处理完立即停止；页面在后台时不刷新。这是有条件的短时轮询，只在有记录正在处理且页面可见时发生，没有记录在处理时没有任何请求。改为服务端推送的方案见待定问题 Q7。

全局 `QueryClient` 默认值：`staleTime` 30 秒，窗口重新聚焦时刷新，查询失败重试 1 次（`ApiError` 中 4xx 不重试）。

---

## 5. 记录：录音、拍照、上传、离线暂存

### 5.1 录音

**格式协商**（`features/capture/lib/recorder-mime.ts`）：按顺序用 `MediaRecorder.isTypeSupported()` 选第一个支持的：

1. `audio/webm;codecs=opus`（Chrome、Edge、Android）
2. `audio/mp4`（iOS Safari、macOS Safari）
3. `audio/ogg;codecs=opus`（Firefox）
4. 都不支持时不传 `mimeType`，用浏览器默认，并以 `recorder.mimeType` 为准

后端统一用 ffmpeg 转码（记录文档），前端不转码。上传时文件名按实际类型取扩展名（`.webm` / `.m4a` / `.ogg`）。

**`useRecorder`**：

```ts
type RecorderState =
  | { status: 'idle' }
  | { status: 'requesting' }                      // 正在请求麦克风权限
  | { status: 'recording'; startedAt: number }
  | { status: 'denied' }                          // 用户拒绝了麦克风权限
  | { status: 'error'; message: string };

interface UseRecorder {
  state: RecorderState;
  elapsedMs: number;
  start(): Promise<void>;
  stop(): Promise<Blob | undefined>;   // 返回录音；时长不足 1 秒时返回 undefined
  cancel(): void;
}
```

- `getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })` 只在用户手势里调用（iOS 要求）。
- `recorder.start(1000)`：每秒产出一个数据块，存在内存数组里，`stop()` 时合并成 `Blob`。
- **最长 20 分钟**：19 分钟时提示「还剩 1 分钟」，20 分钟自动停止并保存。
- 停止或取消后对所有音轨调用 `track.stop()`，释放麦克风（否则 iOS 状态栏一直显示录音标记）。
- 组件卸载、页面隐藏（`visibilitychange`）时停止录音并保存已录内容：iOS 切到后台后录音会被系统打断。
- `NotAllowedError` → `denied`：提示「请在系统设置里允许 Cicada 使用麦克风」；`NotFoundError` → 「没有找到麦克风」。

**交互**（`RecordButton` + `RecordingBar`）：

- **点击录音**：点一下开始；从请求麦克风权限起就显示录音条 `● 准备录音… [取消] [完成]`，录音开始后显示时长 `● 00:42 [取消] [完成]`，点「完成」保存，点「取消」丢弃。不足 1 秒视为误触，丢弃并提示。
- 只要麦克风在用（`requesting` 或 `recording`），界面上就一定有录音条，保证随时能停下来。
- 等权限期间停止或取消：放弃这次录音，权限回来后立即 `track.stop()` 释放麦克风，不开始录音（否则会出现在录音、却没有停止按钮的情况）。
- 录音时用 `aria-live="polite"` 播报「正在录音」「录音已保存」。
- 不做「按住说话」：最初的设计有，2026-12-09 在 iPhone 实测后去掉。iOS 主屏幕网页 App 里，麦克风权限弹框和系统长按手势都会打断按压（`pointercancel`），松手也可能收不到；按压被打断时麦克风还在请求中，停止不生效，结果一直在录，只能点灵动岛切到后台才停。

### 5.2 拍照与选文件

- 拍照：`<input type="file" accept="image/*" capture="environment">`。
- 选文件：`<input type="file" accept="image/*,audio/*,application/pdf,.docx,text/plain,text/markdown,.md" multiple>`，可以多选（iPhone 上从「照片图库」一次勾选多张）。
- 选择后先在前端检查大小：只选了一个且超过 50 MB 时直接提示 `FILE_TOO_LARGE` 的文案；多选时跳过超过 50 MB 的，提示跳过了几个。
- 一次最多保留 20 个，多出的提示后丢弃（每个文件都会单独做一次识别）。
- 多选时面板显示缩略图网格，每张右上角可以移除；说明是共用的。点「保存」后按选择顺序逐个压缩、写进离线队列（§5.4），每个文件一条记录、各自的幂等键，按钮显示「正在保存 2/5…」。中途写入失败（如本机空间不足）就停下，没保存的留在面板里，可以再点保存。后端接口不变，仍是一次上传一个文件。
- 类型只做粗筛，真正的识别和拒绝由后端按文件头完成（`UNSUPPORTED_MEDIA_TYPE`）。
- 照片在压缩前先用 `shared/lib/exif-time.ts` 读出 EXIF 拍摄时间，随上传带上 `takenAt`（压缩会丢掉 EXIF；见[照片相册设计](2026-12-11-photo-albums-design.md) §2）。

### 5.3 图片压缩

`shared/lib/compress-image.ts`：

```ts
/** 长边超过 maxEdge 时等比缩小并转成 JPEG；解码失败或无需压缩时返回原文件。 */
export async function compressImage(file: File, maxEdge = 2048, quality = 0.85): Promise<Blob>;
```

- `createImageBitmap(file, { imageOrientation: 'from-image' })` 解码，保留相机的旋转方向；有 `OffscreenCanvas` 就用它，否则用 `<canvas>`。
- 长边 ≤ 2048 且文件小于 2 MB 时不处理；GIF 不处理（保留动图）。
- 压缩后比原文件还大时，用原文件。
- 解码失败（如部分浏览器不支持 HEIC）时原样上传，由后端处理。
- **原图**：保存附件面板里有照片时显示「原图（总大小）」勾选框。勾选后 JPEG、PNG、WebP、GIF、HEIC 不压缩，原文件（含 EXIF 里的拍摄信息和定位）原样上传；其它服务器不接收的类型仍走压缩（2026-12-14 起服务器接收 HEIC，见 [iOS 相册同步设计](2026-12-14-ios-photo-sync-design.md) §3.3）。选择记在 `localStorage`（键 `cicada.capture.original-photos`），下次默认沿用。原图同样受 50 MB、5000 万像素的上限约束。2026-12-11 用户确认原图完整保留，包括定位。

### 5.4 离线暂存队列

原则：**先存本机，再上传**。所有记录（文字、语音、图片、文件）都先写进 IndexedDB，再立即尝试上传。在线时用户几乎察觉不到这一步，离线或上传失败时记录也不会丢。

**IndexedDB 结构**（用 `idb` 库封装，`features/capture/offline-queue.ts`）：

- 数据库 `cicada-offline`，版本 1，对象仓库 `pendingCaptures`，主键 `localId`，索引 `byCreatedAt`。

```ts
interface PendingCapture {
  localId: string;               // crypto.randomUUID()
  idempotencyKey: string;        // crypto.randomUUID()，重放时不变
  kind: 'text' | 'file';         // file 包括语音、图片和其它文件
  text?: string;                 // 文字内容，或文件的附言
  blob?: Blob;
  fileName?: string;
  mime?: string;
  capturedAt: string;            // 本机记录时间（RFC 3339）
  status: 'pending' | 'uploading' | 'failed';
  attempts: number;
  nextAttemptAt?: number;        // 毫秒时间戳，退避用
  lastErrorCode?: string;
}
```

**上传**：

- 文字：`POST /api/v1/records`，`{ text }`，带 `Idempotency-Key`。
- 文件：`POST /api/v1/records/files`，multipart（`file`、可选 `text`），带 `Idempotency-Key`，通过 `upload()` 报告进度。
- 离线时记录的 `capturedAt` 是否传给后端、后端是否用它作为记录时间，见待定问题 Q8。

**重放时机**：App 启动、`online` 事件、页面重新可见（`visibilitychange`）、每次有新记录入队、每次上传成功后。Safari 不支持 Background Sync，所以只在页面打开时上传；切到后台后未完成的上传，下次打开时继续。

**重放规则**：

- 按 `capturedAt` 顺序逐条上传，同一时间只传一条（避免大文件挤占带宽，也保持顺序）。
- 成功：删除本地条目，让 `['records', 'list']` 失效。
- 网络错误、超时、5xx：`attempts + 1`，退避 2 s、4 s、8 s……最长 5 分钟；只要在线就一直重试。
- 401：暂停整个队列，登录后继续。
- 不可重试的错误（`FILE_TOO_LARGE`、`UNSUPPORTED_MEDIA_TYPE`、`AUDIO_TOO_LONG`、`INVALID_ARGUMENT`）：标记 `failed`，时间线上显示原因和「删除」。
- 幂等键保证同一条记录重放多次只会创建一条。

**存储空间**：首次入队时调用 `navigator.storage.persist()` 申请持久存储（支持情况以浏览器为准）；入队前用 `navigator.storage.estimate()` 检查剩余空间，不足时提示用户先联网上传。

```mermaid
sequenceDiagram
    participant U as 用户
    participant C as CapturePage
    participant Q as 离线队列(IndexedDB)
    participant API as 后端
    U->>C: 点「保存」
    C->>Q: put(PendingCapture)
    C-->>U: 时间线出现「待上传」条目，草稿清空
    C->>Q: flush()
    alt 在线
        Q->>API: POST /api/v1/records (Idempotency-Key)
        API-->>Q: {code: OK, data: record}
        Q->>Q: delete(localId)
        Q-->>C: 让 ['records','list'] 失效
    else 离线 / 网络失败
        Q->>Q: attempts+1，设置 nextAttemptAt
        Note over Q: online / 重新可见 / 下次入队时再试
    end
```

---

## 6. 问答页

### 6.1 事件类型与转换（`features/chat/api.ts`）

```ts
export type ChatEvent =
  | { type: 'turn'; conversationId: string; turnId: string }
  | { type: 'thinking' }
  | { type: 'text'; delta: string }
  | { type: 'tool_start'; callId: string; name: string; label: string }
  | { type: 'tool_end'; callId: string; name: string; ok: boolean }
  | { type: 'citation'; recordId: string; kind: string; title: string; snippet: string; createdAt: Date }
  | { type: 'reminder'; reminderId: string; title: string; nextFireAt: Date; rrule: string | null }
  | { type: 'done'; messageId: string; usage: { inputTokens: number; cacheHitTokens: number; outputTokens: number } }
  | { type: 'error'; code: string; message: string; requestId: string };

export async function* sendMessage(
  conversationId: string,
  text: string,
  signal: AbortSignal,
): AsyncGenerator<ChatEvent> {
  for await (const msg of postEventStream(`/api/v1/conversations/${conversationId}/messages`, { text }, signal)) {
    const event = parseChatEvent(msg);   // zod 按事件名校验 data；未知事件名忽略（向前兼容）
    if (event) yield event;
  }
}
```

事件名和字段严格按共用约定第 6 节。发送消息的请求体字段名（这里写作 `{ text }`）以问答 agent 文档为准。

### 6.2 `useChatStream`

状态用 reducer 管理，组件只读结果：

```ts
interface PendingAnswer {
  turnId?: string;
  text: string;
  thinking: boolean;
  tools: Array<{ callId: string; name: string; label: string; ok?: boolean }>;
  citations: Citation[];                 // 按 recordId 去重，保持到达顺序
  reminders: ReminderSummary[];
  status: 'streaming' | 'done' | 'stopped' | 'error';
  error?: { code: string; message: string; requestId?: string };
}

interface UseChatStream {
  answer: PendingAnswer | undefined;
  isStreaming: boolean;
  send(text: string): Promise<void>;   // 必要时先创建会话
  stop(): void;
}
```

- `text` 事件到达很密，用 `requestAnimationFrame` 合并一帧内的增量再更新状态，避免每个字都重新渲染。
- `done` / `error` / 停止之后：让 `['conversations', 'detail', id]` 和 `['conversations', 'list']` 失效；服务端数据回来后用它替换本地的 `PendingAnswer`。
- `reminder` 事件：立即让 `['reminders']` 失效。
- `TURN_IN_PROGRESS`：提示「上一个问题还在回答中」，并刷新会话（可能是另一个设备或标签页正在提问）。
- 离开页面或切换会话时自动 `stop()`。

```mermaid
sequenceDiagram
    participant U as 用户
    participant P as ChatPage
    participant H as useChatStream
    participant S as stream.ts
    participant API as 后端
    U->>P: 输入并发送
    P->>H: send(text)
    opt 新对话
        H->>API: POST /api/v1/conversations
        API-->>H: {id}
        H->>P: navigate(/chat/:id, replace)
    end
    H->>S: postEventStream(...messages)
    S->>API: POST（Accept: text/event-stream）
    API-->>S: turn / thinking / tool_start / text… / citation / done
    S-->>H: SseMessage
    H-->>P: 更新 PendingAnswer（按帧合并）
    alt 用户点「停止」
        U->>H: stop()
        H->>S: abort()
    end
    H->>H: 让会话查询失效，以服务端会话日志为准
```

### 6.3 Markdown 渲染与引用

- 用 `react-markdown` + `remark-gfm`（表格、列表、删除线），**不启用**原始 HTML（不加 `rehype-raw`），不使用 `dangerouslySetInnerHTML`。
- 自定义 remark 插件 `remarkCitations`：遍历文本节点（跳过代码块和行内代码），把 `[#123]` 拆成自定义节点，渲染为 `CitationChip`。不在 Markdown 源文本上做字符串替换，避免误改代码块里的内容。
- `CitationChip` 显示 `#123`，点击跳转 `recordPath('123')`；如果本轮 `citation` 事件里有这条记录，长按或悬停时显示标题和片段。
- 普通链接：外链加 `target="_blank" rel="noopener noreferrer"`；只允许 `http`、`https`、`mailto` 协议（沿用 react-markdown 默认的 URL 过滤）。
- 流式过程中 Markdown 可能不完整（例如代码块只写了一半），直接按当前文本渲染，`done` 后再渲染一次即为最终结果。

### 6.4 会话历史

`GET /api/v1/conversations/{id}` 需要返回适合展示的消息：用户消息、助手的最终文字、该轮的引用和提醒摘要。会话日志里的工具调用和思考内容不展示。这个投影由问答 agent 文档定义（待定问题 Q9）。

---

## 7. 主题、移动端适配、无障碍

### 7.1 主题

- 样式方案：Tailwind CSS（编码规范要求全项目统一一种）。颜色、间距、圆角、字号定义为 CSS 变量（设计令牌），放在 `src/app/styles/tokens.css`，组件里只用令牌。
- 深色模式：`<html data-theme="light|dark">`，「跟随系统」时根据 `prefers-color-scheme` 设置，并监听变化。选择存在 `localStorage`（键 `cicada.theme`，不是敏感信息）。Tailwind 深色变体的写法以其官方文档为准。
- `index.html` 里放一段极短的内联脚本，在首屏渲染前设置 `data-theme`，避免闪白。这段脚本是静态的，不含任何用户数据。
- `<meta name="theme-color">` 分浅色、深色两个值。

### 7.2 移动端适配

- `<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">`；顶栏和底部导航用 `env(safe-area-inset-*)` 留出刘海和 Home 条位置。
- 输入框字号不小于 16px，避免 iOS 聚焦时自动放大页面。
- 键盘弹出时，问答页的输入栏要贴着键盘：用 `100dvh` 布局；必要时监听 `visualViewport` 的 `resize` 调整（兼容性以实际测试为准）。
- 点击区域不小于 44 × 44 px。
- 列表很长时（库、时间线）先不做虚拟滚动，分页加载即可；单页超过约 500 条再考虑。

### 7.3 无障碍

- 所有只有图标的按钮都有 `aria-label`（「拍照」「添加文件」「停止生成」）；「点击录音」按钮带文字，不需要。
- 底部导航是 `<nav>`，当前页 `aria-current="page"`。
- 录音状态、上传完成、提醒创建成功等提示用 `aria-live="polite"` 播报。
- 流式回答过程中不逐字播报：回答区域在 `done` 之后才设为 live 区域播报一次。
- 底部面板和确认框打开时焦点移入，关闭后回到触发按钮；`Esc` 可关闭。
- 文字和背景的对比度满足 WCAG AA；尊重 `prefers-reduced-motion`，关闭非必要动画。

---

## 8. PWA

### 8.1 Manifest

```json
{
  "name": "Cicada",
  "short_name": "Cicada",
  "description": "个人第二大脑",
  "lang": "zh-CN",
  "start_url": "/",
  "scope": "/",
  "display": "standalone",
  "background_color": "#ffffff",
  "theme_color": "#ffffff",
  "icons": [
    { "src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png" },
    { "src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png" },
    { "src": "/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable" }
  ]
}
```

iOS 另加 `<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">`。颜色值在实现时按设计令牌确定。

### 8.2 vite-plugin-pwa 配置

用 injectManifest 模式，自己写 Service Worker（需要处理推送）。下面是结构示意，选项名以 vite-plugin-pwa 官方文档为准：

```ts
// vite.config.ts（节选）
VitePWA({
  strategies: 'injectManifest',
  srcDir: 'src',
  filename: 'sw.ts',
  registerType: 'prompt',          // 有新版本时提示用户，不自动刷新
  injectManifest: {
    globPatterns: ['**/*.{js,css,html,svg,png,webp,woff2}'],
  },
  manifest: { /* 见 8.1 */ },
  devOptions: { enabled: true, type: 'module' },
}),
```

### 8.3 `src/sw.ts`

只能 import `shared`（dependency-cruiser 规则 `service-worker-uses-shared-only`）。

- **预缓存应用外壳**：`precacheAndRoute(self.__WB_MANIFEST)`、`cleanupOutdatedCaches()`（workbox-precaching）。
- **导航回退**：所有导航请求回退到 `index.html`（单页应用），但排除 `/api/` 开头的路径。
- **不缓存任何 `/api/` 响应**，数据一律走网络，避免显示过期或不该留在本机的内容。
- **更新**：收到页面发来的 `{ type: 'SKIP_WAITING' }` 时调用 `self.skipWaiting()`。
- **push 事件**：

```ts
self.addEventListener('push', (event) => {
  const payload = parsePushPayload(event.data);   // 按共用约定第 7 节校验；不合法时显示通用文案
  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      tag: payload.tag,                 // 同一提醒的通知互相替换
      data: { url: payload.url, ...payload.data },
      actions: payload.actions,         // iOS 不显示
      icon: '/icons/icon-192.png',
      badge: '/icons/badge-72.png',
    }),
  );
});
```

- **notificationclick**：

```ts
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const data = event.notification.data as NotificationData;
  event.waitUntil(handleClick(event.action, data));
});

async function handleClick(action: string, data: NotificationData): Promise<void> {
  if (data.kind === 'reminder' && (action === 'complete' || action === 'snooze-10m')) {
    try {
      if (action === 'complete') {
        await request(`/api/v1/reminders/${data.reminderId}/complete`, { method: 'POST' });
      } else {
        await request(`/api/v1/reminders/${data.reminderId}/snooze`, {
          method: 'POST',
          body: SNOOZE_10M_BODY,   // 请求体以提醒与推送文档为准
        });
      }
      await notifyClients({ type: 'reminders-changed' });
      return;
    } catch {
      // 未登录、网络失败等：退回到打开提醒页，让用户手动处理
    }
  }
  await focusOrOpen(data.url);   // 已有窗口就聚焦并导航，否则 clients.openWindow(url)
}
```

- SW 里调用的是 `shared/api/client.ts` 的 `request()`：同源请求会带上 Cookie，CSRF 请求头照常添加。SW 中没有注册 401 处理函数，失败时走上面的兜底逻辑。
- `pushsubscriptionchange`：重新订阅并调用 `POST /api/v1/push-subscriptions`。各浏览器对这个事件的支持不一致，以实际为准；App 启动时的订阅校验（§8.5）是兜底。

```mermaid
sequenceDiagram
    participant PS as 推送服务
    participant SW as Service Worker
    participant U as 用户
    participant API as 后端
    participant P as 已打开的页面
    PS->>SW: push（共用约定第 7 节的载荷）
    SW->>U: showNotification（tag 去重）
    U->>SW: 点「完成」按钮
    SW->>API: POST /api/v1/reminders/{id}/complete
    alt 成功
        API-->>SW: OK
        SW->>P: postMessage(reminders-changed)
    else 失败
        SW->>U: 打开 /reminders/{id}
    end
```

### 8.4 更新提示

`app/providers.tsx` 中使用 vite-plugin-pwa 提供的 React 注册钩子（`virtual:pwa-register/react` 的 `useRegisterSW`，用法以官方文档为准）：

- 有新版本等待激活时，顶部显示「有新版本」+「刷新」；用户点击后通知 SW 跳过等待并刷新页面。
- 正在录音、上传或生成回答时不显示这个提示，结束后再显示，避免刷新打断操作。
- 「我」页的「检查更新」手动调用一次更新检查。

### 8.5 推送订阅流程

**能力检测**：`'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window`。

**iOS**：

- iOS 16.4 及以上，且必须从主屏幕打开（standalone 模式）才能订阅推送。判断 standalone：`matchMedia('(display-mode: standalone)').matches || navigator.standalone === true`。
- 在 iOS Safari 里（非 standalone）打开时，「开启推送」按钮置灰，显示 `IosInstallGuide`：「点击底部『分享』→『添加到主屏幕』，然后从主屏幕打开 Cicada 再开启推送」，配示意图。
- iOS 通知不显示动作按钮，用户点开后在提醒详情页操作（§2.4）。

**权限请求时机**：只在用户点击「开启推送」时调用 `Notification.requestPermission()`（iOS 要求在用户手势中调用，其它浏览器也会拦截无手势的权限弹窗）。不在首次打开时弹窗。提醒页横幅和第一次创建提醒后的提示，都只是引导用户去点这个按钮。

**订阅步骤**（`usePushSubscription`）：

```mermaid
sequenceDiagram
    participant U as 用户
    participant P as SettingsPage
    participant B as 浏览器
    participant API as 后端
    U->>P: 点「开启推送」
    P->>B: Notification.requestPermission()
    B-->>P: granted
    P->>API: GET /api/v1/push-subscriptions/vapid-public-key
    API-->>P: {publicKey}
    P->>B: registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey})
    B-->>P: PushSubscription
    P->>API: POST /api/v1/push-subscriptions {endpoint, keys, userAgent}
    API-->>P: {id}
    P->>P: localStorage 记下订阅 id
    U->>P: 点「发送测试推送」
    P->>API: POST /api/v1/push-subscriptions/test
```

- `applicationServerKey` 由 base64url 公钥转成 `Uint8Array`。
- 权限被拒（`denied`）：显示「通知权限已被拒绝，请在系统设置里为 Cicada 打开通知」，不再重复请求。
- **关闭推送**：`subscription.unsubscribe()` + `DELETE /api/v1/push-subscriptions/{id}`。
- **启动时校验**：已授权时调用 `pushManager.getSubscription()`。本地有订阅但服务端不认识（订阅被浏览器更换，或服务端因 404/410 删除了它）时，重新 `POST` 一次；后端按 `endpoint` 去重，重复提交无害。
- **`usePushStatus`** 返回：`unsupported`、`needs-install`（iOS 未添加到主屏幕）、`default`（未请求）、`denied`、`subscribed`。

---

## 9. 依赖与工程

### 9.1 依赖清单

版本以安装时为准，用 `pnpm add` 安装最新稳定版。

| 依赖 | 用途 |
|---|---|
| `react`、`react-dom` | 脚手架自带 |
| `react-router` | 路由 |
| `@tanstack/react-query` | 服务端数据获取与缓存 |
| `zod` | 校验环境变量、SSE 事件、推送载荷 |
| `react-markdown`、`remark-gfm` | 回答渲染（不加 `rehype-raw`） |
| `idb` | IndexedDB 封装（离线队列） |
| `date-fns`、`@date-fns/tz` | 日期格式化与时区换算 |
| `tailwindcss`（及其 Vite 插件） | 样式 |
| `vite-plugin-pwa`、`workbox-precaching`、`workbox-routing` | PWA 和 Service Worker |
| 开发：`openapi-typescript` | 生成 `schema.ts` |
| 开发：`vitest`、`jsdom`、`@testing-library/react`、`@testing-library/user-event`、`@testing-library/jest-dom` | 测试（接入清单第 7 步） |
| 开发：`msw` | 在测试中模拟接口 |
| 开发：`fake-indexeddb` | 在测试中模拟 IndexedDB |
| 开发：`prettier`、`oxlint`、`oxlint-tsgolint`、`dependency-cruiser`、`@swc/core` | 格式化、lint、架构守护（接入清单第 5、6 步） |

图标用内联 SVG 组件，不引入图标库；以后确实需要再加。

### 9.2 环境变量

`shared/config.ts` 用 zod 校验 `import.meta.env`：

| 变量 | 默认 | 说明 |
|---|---|---|
| `VITE_API_BASE_URL` | 空（同源） | 只有前后端不同源部署时才需要 |
| `VITE_APP_VERSION` | 构建时注入 | 「我」页显示 |

不放任何密钥。

### 9.3 本地开发

- `vite.config.ts` 的 `server.proxy` 把 `/api` 代理到 `http://localhost:8000`，SSE 通过代理正常工作。
- Service Worker 在开发模式下也启用（`devOptions.enabled`），方便调试推送；推送需要 HTTPS 或 `localhost`。
- 在手机上调试 PWA 和推送，需要部署到有 HTTPS 的环境，或者用内网穿透提供 HTTPS 地址（见部署文档）。

---

## 10. 测试要点

**单元测试**（Vitest）：

- `SseParser`：数据块在一行中间断开；中文字符被切在两个数据块之间；`\r\n` 换行；注释行；多行 `data:`；一个数据块里有多条消息；`data` 不是合法 JSON。
- `parseChatEvent`：每种事件的合法数据；缺字段时报错；未知事件名被忽略。
- `client.ts`：解开统一响应体；`code !== 'OK'` 抛 `ApiError`；401 调用处理函数；超时得到 `TIMEOUT`；用户取消得到 `ABORTED`；写请求带 CSRF 请求头，GET 不带。
- `recorder-mime`：不同的 `isTypeSupported` 返回值组合下选出的格式。
- RRULE 与「重复」选项的互相转换（含每年、农历每月、农历每年，按提醒时区取当天日期）；无法识别的 RRULE 归为「自定义」。
- 公历 → 农历：春节前后、闰月、数据表两端；与后端 borax 的结果一致。
- `compressImage`：长边计算、小图不处理、压缩后更大时返回原图（用替身 canvas）。
- 离线队列（`fake-indexeddb`）：入队、按时间顺序上传、成功删除、网络错误退避、不可重试错误标记失败、401 暂停、重放时幂等键不变。

**组件测试**（Testing Library + MSW，从用户视角断言）：

- 登录：密码错误显示提示；成功后跳回 `next`；`next` 是站外地址时跳首页。
- 记：输入后保存，时间线立刻出现「待上传」再变成服务端条目；离线时保存，联网后自动上传；处理失败的记录可以重试。
- 问：模拟一轮完整事件流，依次显示「思考中」、工具状态、文字、引用卡片、提醒卡片；点「停止」后保留已有文字；`error` 事件显示错误提示；`TURN_IN_PROGRESS` 显示对应提示。
- 回答中 `[#123]` 渲染成链接，代码块里的 `[#123]` 保持原样；回答里的 HTML 标签按纯文本显示。
- 提醒：按状态分组；推迟面板的选项；`REMINDER_IN_PAST` 显示在时间字段下方。
- 库：搜索防抖；筛选条件写进 URL，刷新后保持；删除后返回列表。
- 我：iOS 非 standalone 时显示添加到主屏幕引导；权限被拒时显示设置引导。

**手工验证清单**（自动化测不到的部分，上线前在真机上过一遍）：

- iPhone（iOS 16.4+）：添加到主屏幕、开启推送、收到提醒、点开进入提醒详情；点击录音（含首次弹麦克风权限时取消）；拍照上传。
- Android Chrome：推送通知上的「完成」「10 分钟后」按钮生效。
- 断网记录 → 恢复网络 → 自动上传，没有重复记录。
- 发布新版本后出现更新提示，刷新后生效。

---

## 11. 待定问题

> 2026-12-07 交叉核对后：本节中涉及跨文档约定的条目，已在[详细设计索引与共用约定第 10 节](2026-12-07-detailed-design-index.md#10-汇总后已统一的决定)统一；用户已确认的决定见该文第 11 节。两处都没有提到的条目，按本节写的默认做法执行。

| # | 问题 | 影响 | 建议 |
|---|---|---|---|
| Q1 | CSRF 请求头的名称和取值 | `shared/api/csrf.ts`、SW 中的请求 | 按鉴权与安全文档确定后填入，前端只在这一处维护 |
| Q2 | 记录接口是否返回「由该记录创建的提醒」（`createdReminders`） | 「记」页的「已设提醒 [撤销]」卡片、库详情 | 由记录文档在列表和详情响应里加上这个字段 |
| Q3 | 错过的提醒在接口里怎么表示（单独状态，还是 `fired` 加标记） | 提醒页「已错过」分组 | 以提醒与推送文档为准，前端已预留分组 |
| Q4 | 「我」页显示当前模型配置需要哪个接口 | 「我」页 | 建议并入 `GET /api/v1/usage-stats` 的响应，或另加只读接口；确定前先不显示 |
| Q5 | 数据导出很大（含大量原文件）时，`fetch` 读成 `Blob` 会占用大量内存 | 导出 | MVP 先这样做；数据量大了再改为后端生成文件、前端用普通链接下载（需要后端支持一次性下载链接） |
| Q6 | 前端从哪里拿到用户时区 `user.timezone` | 时间显示、提醒时间输入 | 建议 `GET /api/v1/auth/me` 返回 `{timezone, locale}`；确定前默认使用设备时区 |
| Q7 | 记录处理状态的更新方式 | 「记」页、库 | MVP 用「有处理中的记录且页面可见时每 3 秒刷新」，没有处理中的记录时不发请求。你之前要求后台不要空转轮询，如果前端也希望完全事件驱动，可以由后端加一个记录状态的 SSE 推送接口，需要在记录文档中增加 |
| Q8 | 离线记录的本机时间 `capturedAt` 是否上传、后端是否作为记录时间 | 离线记录在时间线上的位置 | 建议 `POST /records` 和 `POST /records/files` 接受可选的 `capturedAt`，后端在合理范围内采用；由记录文档决定 |
| Q9 | 会话详情接口返回的消息结构（展示用投影） | 问答页历史消息、引用与提醒卡片的回显 | 由问答 agent 文档定义：用户消息、助手最终文字、该轮的引用和提醒摘要，不含工具消息和思考内容 |
| Q10 | 推迟接口的请求体（预设选项还是绝对时间） | 推迟面板、SW 的「10 分钟后」按钮 | 以提醒与推送文档为准；前端封装在 `snoozeReminder()` 和 `SNOOZE_10M_BODY` 两处 |
