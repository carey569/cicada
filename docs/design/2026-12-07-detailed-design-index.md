# 详细设计索引与共用约定

- 作者：Claude Code（根据需求讨论起草）
- 创建日期：2026-12-07
- 最后更新：2026-12-11（新增照片相册设计；2026-12-07 各份详细设计写完后做了交叉核对，结论见第 10 节；用户确认的决定见第 11 节）
- 状态：评审中

总方案 [2026-12-07-cicada-design.md](2026-12-07-cicada-design.md) 定方向，各份详细设计把每一章落到可以直接写代码的粒度。本文列出各份文档，并规定它们共同遵守的约定：表名、ID、命名、跨领域端口、流式事件和推送载荷的格式。几份文档写到同一件事时，以本文为准；本文要改时，先改本文，再改各份文档。

代码结构和分层以 [后端架构规范](../standards/2026-12-07-backend-architecture.md) 和 [前端架构规范](../standards/2026-12-07-frontend-architecture.md) 为准。

---

## 1. 文档索引

| 文档 | 覆盖总方案章节 | 后端领域 / 模块 | 阶段 |
|---|---|---|---|
| [平台层](2026-12-07-platform-detailed-design.md) | §2、§4.8、§4.9、§6.3 | `platform/`：配置、日志、统一响应、数据库与迁移、任务队列、worker 唤醒、事件日志、文件存储、可观测 | Phase 0 |
| [鉴权与安全](2026-12-07-identity-security-detailed-design.md) | §1.3、§4.7、§13 | `identity` 领域；CSRF、限流、SSRF、提示注入、文件下载安全 | Phase 0 |
| [模型层](2026-12-07-model-layer-detailed-design.md) | §5 | `platform/llm`：角色路由、openai-completions、volcengine-asr-realtime（默认语音转写）、openai-chat-audio / volcengine-asr（备选）、嵌入、用量计费、能力声明 | Phase 0 |
| [记录与检索](2026-12-07-records-detailed-design.md) | §3、§4.3、§4.6 | `records` 领域：录入、加工流水线、分块、向量化、混合检索 | Phase 0 |
| [问答 agent](2026-12-07-assistant-agent-detailed-design.md) | §4.4 | `assistant` 领域：会话日志、agent 循环、钩子、工具、提示词、SSE | Phase 0 |
| [提醒与推送](2026-12-07-reminders-notifications-detailed-design.md) | §4.5 | `reminders`、`notifications` 领域 | Phase 0 |
| [前端 PWA](2026-12-07-frontend-pwa-detailed-design.md) | §4.1 | `frontend/`：页面、功能模块、SSE 客户端、离线暂存、Service Worker | Phase 0 |
| [照片相册](2026-12-11-photo-albums-design.md) | §7.3 照片部分 | `records` 领域：拍摄时间、相册、重复照片折叠、定期整理任务、缩略图 | 提前到 Phase 0 之后 |
| [部署与运维](2026-12-07-deployment-detailed-design.md) | §2.1、§4.8 备份部分 | `deploy/`：镜像、Compose、Caddy、首次启动、备份恢复、升级 | Phase 0 |
| [自进化](2026-12-07-self-evolution-detailed-design.md) | §7 | `memory`、`evolution`、`skills` 领域 | Phase 1–4 |
| [习惯与决策](2026-12-07-habits-decisions-detailed-design.md) | §8、§9 | `habits`、`decisions` 领域 | Phase 2–3 |

---

## 2. 数据库约定

- PostgreSQL 16 + pgvector。所有表在默认 schema 下，表名用复数 snake_case。
- 主键统一 `id bigint GENERATED ALWAYS AS IDENTITY`；外键列名 `<实体>_id`。
- 时间列一律 `timestamptz`，存 UTC；通用列 `created_at timestamptz NOT NULL DEFAULT now()`、`updated_at`（由应用写入）、软删除用 `deleted_at`。
- 枚举用 `text` + `CHECK` 约束，不用 PostgreSQL 的 enum 类型（加值不用改类型，迁移简单）。
- 半结构化数据用 `jsonb`；向量列 `vector(1024)`。
- 迁移用 Alembic，统一放在 `backend/alembic/versions/`；ORM 模型写在各领域的 `adapters/db/models.py`。

**表的归属**（只有归属的领域能读写这张表；别的领域要用，走跨领域端口）：

| 表 | 归属 | 定义在哪份文档 |
|---|---|---|
| `settings`、`jobs`、`events`、`files` | platform | 平台层 |
| `llm_calls` | platform/llm | 模型层 |
| `records`、`chunks` | records | 记录与检索 |
| `conversations`、`turns`、`messages` | assistant | 问答 agent |
| `reminders`、`reminder_fires` | reminders | 提醒与推送 |
| `push_subscriptions` | notifications | 提醒与推送 |
| `login_attempts` | identity | 鉴权与安全（密码哈希和 JWT 密钥存在 `settings`，键见下） |
| `memories`、`profile_versions`、`memory_cursors` | memory | 自进化 |
| `feedback`、`guidelines`、`evolutions`、`reflections`、`eval_runs` | evolution | 自进化 |
| `skills`、`skill_runs` | skills | 自进化 |
| `habits`、`habit_logs` | habits | 习惯与决策 |
| `decisions` | decisions | 习惯与决策 |
| `links` | evolution | 自进化（记录 / 记忆之间的关联） |

`files` 是通用文件元数据表，由 platform 提供存储服务，records 通过 `records.file_id` 引用。

**`settings` 的键**：

| 键 | 归属 | 内容 |
|---|---|---|
| `identity.password_hash` | identity | argon2 哈希 |
| `identity.jwt_secret` | identity | 首次启动生成；环境变量 `CICADA_JWT_SECRET` 优先 |
| `identity.session_epoch` | identity | 会话版本号；改密码或「退出所有设备」时加一，旧会话随即失效 |
| `notifications.vapid` | notifications | `{publicKey, privateKey, subject}` |
| `user.timezone` | platform | 默认 `Asia/Shanghai` |
| `user.locale` | platform | 默认 `zh-CN` |
| `platform.backup.last_success_at` | platform | 最近一次成功备份 `{at, file, bytes}`，由 `cicada backup-status record` 写入 |
| `platform.cron.<名字>.last_run_at` | platform | 定时任务上次执行时间（平台层 §7.4） |
| `<领域>.<参数名>` | 各领域 | 可调参数（如 `records.reminder_intent_threshold`），由所属领域读取；自进化只能经平台层 `SettingsStore` 修改并写进化日志 |

---

## 3. 接口约定（补充后端架构规范第 5 节）

- ID 对外是字符串（`bigint` 转字符串），时间是带时区的 RFC 3339。
- 业务时间（「明天 9 点」）按 `user.timezone` 理解，存储和传输都用 UTC。
- 接口列表以总方案 §4.2 为准；各领域文档给出请求和响应的 JSON 示例。

---

## 4. 命名

### 4.1 任务类型（`jobs.type`）

格式 `<领域>.<动作>`。Phase 0：

| 类型 | 归属 | 说明 |
|---|---|---|
| `records.process` | records | 加工一条记录（提取正文 → 加工 → 分块向量化） |
| `records.reindex` | records | 换嵌入模型后重算向量（分批） |
| `platform.maintenance` | platform | 每日维护：清理未挂接文件、临时文件、过期任务和事件 |
| ~~`platform.backup`~~ | — | 不使用：备份由宿主机 systemd timer 执行（部署文档） |

Phase 1+ 的任务类型由对应文档定义，同样遵守这个格式。

提醒到点推送**不走任务队列**，由 worker 唤醒循环直接调用 `reminders` 的 `FireDueReminders` 用例（总方案 §4.9）。

### 4.2 事件类型（`events.type`）

格式 `<领域>.<对象>.<动作过去式>`，全小写。Phase 0：

| 领域 | 事件类型 |
|---|---|
| records | `records.record.created`、`records.record.processed`、`records.record.failed`、`records.record.updated`、`records.record.deleted` |
| assistant | `assistant.turn.started`、`assistant.turn.completed`、`assistant.turn.failed`、`assistant.turn.cancelled`、`assistant.tool.called` |
| reminders | `reminders.reminder.created`、`reminders.reminder.updated`、`reminders.reminder.fired`、`reminders.reminder.completed`、`reminders.reminder.snoozed`、`reminders.reminder.cancelled`、`reminders.reminder.missed` |
| notifications | `notifications.push.sent`、`notifications.push.failed`、`notifications.subscription.created`、`notifications.subscription.removed` |
| identity | `identity.login.succeeded`、`identity.login.failed`、`identity.password.changed`、`identity.sessions.revoked` |

`events` 的 `subject_type` 用单数实体名（`record`、`reminder`、`conversation`……），`subject_id` 存字符串化的 ID。

### 4.3 错误码

通用错误码见后端架构规范。领域错误码以领域实体为前缀：

| 领域 | 错误码 |
|---|---|
| records | `RECORD_NOT_FOUND`、`RECORD_NOT_RETRYABLE`、`RECORD_CONTENT_IMMUTABLE`、`FILE_TOO_LARGE`、`UNSUPPORTED_MEDIA_TYPE`、`AUDIO_TOO_LONG`；只出现在记录 `error.code` 字段里的：`RECORD_FILE_MISSING`、`RECORD_PROCESSING_FAILED` |
| assistant | `CONVERSATION_NOT_FOUND`、`MODEL_UNAVAILABLE`、`TURN_IN_PROGRESS`、`TURN_NOT_FOUND`、`APPROVAL_NOT_PENDING`、`TURN_CANCELLED`、`CONTEXT_TOO_LONG`（后两个只出现在 SSE 的 `error` 事件） |
| reminders | `REMINDER_NOT_FOUND`、`REMINDER_IN_PAST`、`REMINDER_INVALID_RRULE`、`REMINDER_NOT_ACTIVE` |
| notifications | `PUSH_SUBSCRIPTION_NOT_FOUND`、`PUSH_NOT_CONFIGURED` |
| identity | `LOGIN_FAILED`、`LOGIN_THROTTLED`、`PASSWORD_NOT_SET`、`CSRF_CHECK_FAILED` |

通用错误码在后端架构规范第 5 节的基础上补充了 `PAYLOAD_TOO_LARGE`（413）、`RATE_LIMITED`（429）、`UNAVAILABLE`（503）。各领域文档可以补充，但不改已列出的含义。

### 4.4 配置

- 环境变量统一前缀 `CICADA_`（例如 `CICADA_DATABASE_URL`、`CICADA_DATA_DIR`、对外地址 `CICADA_PUBLIC_ORIGIN`）。平台层的 `Settings` 声明全部变量，各领域的变量按领域分组；`.env.example` 的完整清单以部署文档第 6 节为准。模型服务的密钥沿用各家习惯名（`DEEPSEEK_API_KEY`、`VENUS_API_KEY`、`ARK_API_KEY`；备选的火山引擎极速版用 `VOLC_ASR_API_KEY`），在 `models.yaml` 里引用。
- 模型配置只在 `backend/config/models.yaml`，格式见总方案 §5.2。

---

## 5. 跨领域端口（Phase 0）

领域之间不互相 import。调用方在自己的 `app/ports.py` 中定义端口和所需的数据类型（各领域各定义一份，不共享），由调用方的适配器调用被调用方的用例。下表固定端口名和语义，各文档按此编写：

| 调用方 | 端口 | 方法（async） | 实现方式 |
|---|---|---|---|
| assistant | `RecordSearch` | `search(query, kinds=None, since=None, until=None, limit=8) -> list[RecordHit]`；`get(record_id, offset=0) -> RecordContent` | `assistant/adapters/records.py` 调用 records 的 `SearchRecords`、`GetRecord` |
| assistant | `RecordWriter` | `save_text(text, tags=None) -> RecordRef` | 调用 records 的 `CaptureText` |
| assistant | `ReminderBook` | `create(...)`、`list(...)`、`update(...)`、`cancel(reminder_id)` | `assistant/adapters/reminders.py` 调用 reminders 的对应用例，`source='chat'` |
| records | `ReminderScheduler` | `schedule(intent: ReminderIntent, source_record_id) -> ReminderRef`；`cancel_for_record(record_id) -> int`（删除记录时取消它识别出、还没触发的提醒） | `records/adapters/reminders.py` 调用 reminders 的 `CreateReminder`，`source='capture'` |
| reminders | `Notifier` | `notify(notification: Notification) -> DeliveryReport` | `reminders/adapters/notifications.py` 调用 notifications 的 `SendNotification` |

`RecordHit` 至少包含：`record_id`、`kind`、`title`、`snippet`、`created_at`、`score`。

实现时落定的导出名（模块通过 `DomainModule.exports` 导出，其它模块的适配器按名字取）：

| 模块 | 导出名 | 用途 |
|---|---|---|
| records | `agent.search`、`agent.read`、`agent.capture_text` | assistant 的 `RecordSearch`、`RecordWriter` |
| reminders | `create_reminder`、`update_reminder`、`cancel_reminder`、`list_reminders`、`get_reminder`、`complete_reminder`、`snooze_reminder`、`cancel_reminders_for_record` | assistant 的 `ReminderBook`、records 的 `ReminderScheduler` |
| notifications | `send_notification` | reminders 的 `Notifier` |
| identity | `auth.reauthenticate` | 导出数据前重新校验密码 |
| 各模块 | `data_export.dump` | `POST /api/v1/exports` 汇总打包（records、reminders、assistant 提供） |
| 各模块 | `cli.*` | 命令行扩展命令（`set-password`、`revoke-sessions`、`notify`、`rotate-vapid`、`reindex`、`check-models`） |

各领域的 `APIRouter` 只写自己的前缀（如 `/reminders`），`/api/v1` 由组合根统一加上。

---

## 6. 对话流事件（SSE）

由问答 agent 文档负责完整定义，前端按此实现。事件名和 `data`（camelCase JSON）：

| 事件 | data | 说明 |
|---|---|---|
| `turn` | `{conversationId, turnId}` | 第一条事件，告诉前端本轮的 ID |
| `thinking` | `{}` | 模型在思考，前端显示「思考中…」；可能出现多次 |
| `text` | `{delta}` | 回答的文字增量 |
| `tool_start` | `{callId, name, label}` | `label` 是给人看的说明，如「正在检索记录：跑步」 |
| `tool_end` | `{callId, name, ok}` | — |
| `approval` | `{callId, name, question, content, items: [{text, kind}], note, timeoutSeconds}` | 2026-12-10 增加：这个工具调用要先请你确认（目前只有联网搜索词里有个人信息时），前端显示确认卡片；用 `POST .../turns/{turnId}/approvals/{callId}` 回应 |
| `approval_end` | `{callId, outcome}` | 确认的结果：`allowed` / `denied` / `expired`（超时按不允许处理） |
| `citation` | `{recordId, kind, title, snippet, createdAt}` | 回答中引用的记录，前端渲染成卡片；同一记录只发一次 |
| `reminder` | `{reminderId, title, nextFireAt, rrule}` | 本轮创建或修改了提醒，前端显示提醒卡片 |
| `done` | `{messageId, usage: {inputTokens, cacheHitTokens, outputTokens}}` | 最后一条事件 |
| `error` | `{code, message, requestId}` | 出错时代替 `done`，作为最后一条事件 |

回答正文里的引用写成 `[#记录id]`，前端把它替换成链接。

---

## 7. 推送载荷

notifications 发出的 Web Push 载荷（JSON），由提醒与推送文档负责，Service Worker 按此实现：

```json
{
  "title": "提醒：给妈妈打电话",
  "body": "19:00 · 来自记录 #123",
  "url": "/reminders/45",
  "tag": "reminder-45",
  "data": { "kind": "reminder", "reminderId": "45" },
  "actions": [
    { "action": "complete", "title": "完成" },
    { "action": "snooze-10m", "title": "10 分钟后" }
  ]
}
```

- `data` 里还带 `fireId`（这一次触发的 ID）：通知按钮的「完成」「推迟」只作用于这一次触发，重复点击不会推迟两次。
- `tag` 相同的通知会互相替换，避免同一提醒堆叠。
- `actions` 在 iOS 上不显示；点击通知一律打开 `url`。
- `data.kind` 一律用短横线写法，取值登记如下：

  | `data.kind` | 来源 | 阶段 |
  |---|---|---|
  | `reminder` | 提醒到点 | Phase 0 |
  | `reminder-missed` | 停机恢复后的错过汇总 | Phase 0 |
  | `test` | 测试推送 | Phase 0 |
  | `ops` | 运维告警（`cicada notify`） | Phase 0 |
  | `insight` | 每日小结、周回顾 | Phase 1 |
  | `skill-proposal`、`skill-result` | 技能提议、技能定时运行结果 | Phase 4 |
  | `habit` | 习惯提醒（带「打卡」按钮） | Phase 2 |
  | `decision-review` | 决策复盘提醒 | Phase 3 |

---

## 8. 模型角色

沿用总方案 §5.1：对话类角色 `agent`、`fast`、`vision`、`reflect` 默认都是 `deepseek-flash`（思考开关和 effort 不同），`embedding` 是讯飞 Venus 上的 `qwen/text-embedding-v4`（1024 维），`asr` 是火山方舟上的 `doubao-seed-2-0-mini-260428`（2026-12-08 起，用 Chat Completions 的 `input_audio` 转写，按 token 计费；火山引擎「大模型录音文件识别（极速版）」保留为备选，模型层和记录的详细设计里关于极速版的描述仍然有效）。详细设计里只写角色，不写死模型名（配置示例除外）。

---

## 9. 文档写法

- 文件名和开头格式同本文；状态写「评审中」。
- 每份文档开头说明对应总方案哪几节、包含什么、明确不包含什么（以及在哪份文档里）。
- 建议章节：范围 → 领域模型与数据表（DDL）→ 用例与流程（时序图用 mermaid）→ 接口（请求 / 响应示例、错误码）→ 关键算法与提示词 → 配置项 → 异常与边界情况 → 测试要点 → 待定问题。按模块实际情况取舍，不凑章节。
- 代码示例用 Python async（后端）或 TypeScript（前端），路径和分层符合架构规范。
- 只写本模块的设计；用到别的模块时引用对应文档，不重复展开。

---

## 10. 汇总后已统一的决定

各份详细设计写完后做了一次交叉核对。下面这些跨文档的问题已经统一，以此为准；标「已改」的，对应文档的正文已同步修改，其余以本表为准，实现时照此执行。

| # | 问题 | 决定 | 涉及文档 |
|---|---|---|---|
| 1 | 对外地址的环境变量有三个名字 | 统一为 `CICADA_PUBLIC_ORIGIN`（如 `https://cicada.example.com`），CSRF 的 Origin 校验和 VAPID subject 的兜底都用它 | 平台层、提醒与推送（已改）、部署、鉴权 |
| 2 | 健康检查路径不一致 | `GET /api/v1/health/live`（进程存活）、`GET /api/v1/health/ready`（数据库可用），都免登录；Docker 健康检查和外部探活用 `ready` | 平台层、鉴权（已改）、部署（已改） |
| 3 | CSRF 请求头 | 写请求带 `X-Cicada-Csrf: 1`，同时校验 `Origin` / `Sec-Fetch-Site`，不开 CORS | 鉴权、前端（已改） |
| 4 | 幂等的实现 | Phase 0 不建通用 `idempotency_keys` 表；`POST /records`、`POST /records/files` 的幂等由 `records.idempotency_key` 唯一列在同一事务内保证 | 平台层（已改）、记录 |
| 5 | 备份由谁触发 | 宿主机 systemd timer 执行备份脚本；`platform.backup` 任务类型不使用；成功后 `cicada backup-status record` 写 `platform.backup.last_success_at` | 部署（已改）、平台层 |
| 6 | 新增 CLI 命令 | `cicada healthcheck --api URL / --worker`、`cicada backup-status record`、`cicada notify` | 平台层（已改）、部署（已改） |
| 7 | 新增表 | `turns`（同一会话单轮互斥、失败轮次回收）、`memory_cursors`、`eval_runs`，已加入第 2 节 | 问答 agent、自进化 |
| 8 | 通用错误码不够 | 补 `PAYLOAD_TOO_LARGE`、`RATE_LIMITED`、`UNAVAILABLE` | 后端架构规范（已改） |
| 9 | SSE 事件清单不一致 | 以本文第 6 节为准（含 `turn`、`reminder`） | 后端架构规范（已改） |
| 10 | 推送载荷 | `data` 加 `fireId`；`data.kind` 统一短横线写法并登记在第 7 节 | 提醒与推送、自进化（已改） |
| 11 | 提醒状态 | 增加 `missed`：单次提醒迟到超过 24 小时标为错过，停机恢复后补发一条错过汇总 | 提醒与推送、总方案（已改） |
| 12 | JWT 密钥存放 | 首次启动生成并存 `settings`，`CICADA_JWT_SECRET` 优先；模型服务的密钥只放 `.env` | 鉴权、总方案（已改） |
| 13 | 只有日期没有钟点的提醒 | 默认当天 09:00，记录加工和对话两处一致 | 记录、问答 agent |
| 14 | 自动识别提醒的范围 | 只有文字和语音记录能自动创建提醒；链接、文档、图片里识别出的只给建议卡片，用户点「设为提醒」才创建 | 鉴权（提示注入）、记录、前端 |
| 15 | 接口补充 | `GET /conversations/{conversation_id}/turns`、`GET /push-subscriptions`、健康检查，已补进总方案 §4.2；`GET /usage-stats` 的路由放在 `platform/llm/api.py` | 总方案（已改）、模型层 |
| 16 | 后续阶段的扩展点 | Phase 1：记录类型加 `insight`、敏感标记；Phase 2–3：提醒 `source` 加 `habit`、`decision` 并加 `source_ref`，记忆类型加 `lesson`、状态加 `dormant`；决策流程需要的最小技能加载（内置技能 + `use_skill`）提前到 Phase 3 | 记录、提醒、自进化、习惯与决策 |
| 17 | 领域端口和表字段的细化 | 各领域文档新增的端口（如 records 的 `AudioTranscoder`、`Tokenizer`）、表字段和接口签名细节（如模型层的 `CallContext`），以各自文档为准；后端架构规范 2.1 节的表格只列主要端口，实现时同步补齐 | 各文档 |

## 11. 用户已确认的决定（2026-12-07）

下面 6 个问题，用户确认全部按建议执行：

| # | 问题 | 决定 | 落到哪里 |
|---|---|---|---|
| 1 | 服务器放在哪里 | 改为用用户已有的大陆服务器和已备案域名（原定香港或海外，已取消）。模型服务都在国内，直连即可；Docker Hub 需要镜像加速；安卓手机在大陆收不到 Web Push（连不上 FCM），iPhone 不受影响，用安卓手机时需要备用提醒渠道。已确认：服务器 2 核 4G 以上，80/443 空闲，由 Caddy 直接对外并自动申请证书；用户用 iPhone 接收提醒，Phase 0 不做备用提醒渠道 | 总方案 §0（已改）、部署（已改） |
| 2 | 记录处理状态怎么刷新 | 有记录在处理且页面可见时，前端每 3 秒查一次；没有处理中的记录就不发请求 | 前端 PWA（按其默认做法） |
| 3 | 「停止生成」按钮 | 要。新增 `POST /api/v1/conversations/{conversation_id}/turns/{turn_id}/cancel`，轮次状态加 `cancelled`，该轮整轮不进入后续上下文 | 问答 agent、前端、总方案 §4.2（已改） |
| 4 | 删除记录时 | 原文件保留 30 天可恢复，之后由 `platform.maintenance` 清理没有被未删除记录引用的文件；由该记录识别出、还没触发的提醒一并取消（records 的 `ReminderScheduler` 端口增加 `cancel_for_record(record_id)`，调用 reminders 的 `CancelReminder`） | 记录、平台层、提醒与推送 |
| 5 | 自进化调优通过回测后 | 自动生效，可在进化日志一键回滚（`evolution.auto_apply` 默认 `true`） | 自进化（按其默认做法） |
| 6 | 每日小结推送 | 默认关，在「我」里打开 | 自进化（已改） |

各文档「待定问题」里的其余条目，没有在第 10 节统一、也不在上表的，按该文档写的默认做法执行，例如：导出数据前再输一次密码；改密码先只用命令行；记录里有多个链接时按普通文字处理；改时区后已有的重复提醒保持原时区；镜像在服务器上构建。习惯和决策页面放在哪个标签、一周从周几开始、L3 代码技能用哪种沙箱，留到对应阶段再定。
