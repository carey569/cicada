# 提醒与推送详细设计

- 作者：Claude Code（根据需求讨论起草）
- 创建日期：2026-12-07
- 最后更新：2026-12-10
- 状态：评审中

## 1. 范围

对应总方案 [§4.1（推送部分）、§4.2、§4.5、§4.9、§6](2026-12-07-cicada-design.md)，覆盖两个后端领域：

| 领域 | 包含 |
|---|---|
| `reminders` | 提醒的领域模型与状态流转、重复规则、推迟 / 完成 / 取消、到点触发（含补发和错过）、供 worker 唤醒循环使用的 `NextDueTime`、提醒相关接口 |
| `notifications` | Web Push 订阅管理、VAPID 密钥、发送与失效订阅清理、测试推送、推送订阅相关接口 |

不在本文：

- worker 唤醒循环本身（LISTEN/NOTIFY、截止时间等待、`notify_wakeup()` 函数）→ [平台层](2026-12-07-platform-detailed-design.md)。本文只定义提醒表上的触发器和 worker 要调用的两个用例。
- 自然语言解析成提醒（`create_reminder` 工具、提示词）→ [问答 agent](2026-12-07-assistant-agent-detailed-design.md)；从记录里识别提醒意图 → [记录与检索](2026-12-07-records-detailed-design.md)。
- 提醒页、设置页、Service Worker 的前端实现 → [前端 PWA](2026-12-07-frontend-pwa-detailed-design.md)。本文给出 Service Worker 要调用的接口和载荷格式。
- 登录 Cookie、CSRF 请求头、SSRF 校验函数 → [鉴权与安全](2026-12-07-identity-security-detailed-design.md)。

代码位置（相对 `backend/`）：

```
src/cicada/reminders/
  domain/model.py          # Reminder、ReminderStatus、FireOutcome、RecurrenceWindow
  domain/errors.py
  app/ports.py             # ReminderRepository、RecurrenceCalculator、Notifier、Clock、EventLog、UnitOfWork
  app/create_reminder.py  update_reminder.py  snooze_reminder.py  complete_reminder.py
  app/cancel_reminder.py  list_reminders.py   fire_due_reminders.py  next_due_time.py
  app/preview_reminder.py  # 按新建的规则算出第一次提醒的时间，不保存（records 的建议卡片用）
  adapters/api/            # router.py、schemas.py、errors.py
  adapters/db/             # models.py、repository.py
  adapters/rrule.py        # RecurrenceCalculator：公历规则用 dateutil，农历规则转给 lunar.py
  adapters/lunar.py        # 农历规则（RSCALE=CHINESE）的解析与展开，换算用 borax
  adapters/rule_parts.py   # 两种规则共用的拆解与校验
  adapters/notifications.py  # 实现 Notifier，调用 notifications 的 SendNotification
src/cicada/notifications/
  domain/model.py          # PushSubscription、DeliveryReport
  app/ports.py             # SubscriptionRepository、PushSender、VapidKeyStore、EventLog、UnitOfWork
  app/subscribe.py  unsubscribe.py  send_notification.py  send_test_notification.py  get_vapid_public_key.py
  adapters/api/  adapters/db/
  adapters/webpush.py      # pywebpush 实现 PushSender
  adapters/vapid.py        # settings 表实现 VapidKeyStore
```

---

## 2. reminders 领域模型

### 2.1 字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `ReminderId`（int） | — |
| `title` | str | 1–200 字 |
| `note` | str \| None | ≤ 2000 字 |
| `status` | `ReminderStatus` | 见 2.2 |
| `timezone` | str | IANA 时区名，创建时取用户时区（`user.timezone`，默认 `Asia/Shanghai`）。重复规则按这个时区的「墙上时间」展开 |
| `anchor_at` | datetime（UTC） | 单次提醒：计划时间。重复提醒：RRULE 的 DTSTART（第一次的计划时间，可以在过去） |
| `rrule` | str \| None | RFC 5545 的 RRULE 部分，不带 `RRULE:` 前缀，例如 `FREQ=WEEKLY;BYDAY=MO;BYHOUR=9;BYMINUTE=0`；农历用 RFC 7529 的 `RSCALE=CHINESE`，见 §2.6。为空表示单次提醒 |
| `due_at` | datetime \| None | 当前这一次的计划时间。单次提醒等于 `anchor_at`；重复提醒是「下一次还没触发的」那次；重复系列结束后为空 |
| `snooze_until` | datetime \| None | 推迟到的时间；为空表示没有推迟 |
| `snoozed_occurrence_at` | datetime \| None | 被推迟的是哪一次（重复提醒用来区分推迟的旧一次和即将到来的新一次） |
| `next_fire_at` | datetime \| None | worker 下一次要处理它的时间 = `min(due_at, snooze_until)`；只在 `active` 时有值。冗余存储，供索引、触发器和 `NextDueTime` 使用 |
| `source` | `chat` / `capture` / `manual` | 从哪里创建 |
| `source_record_id` | int \| None | 从记录识别出来时的记录 ID |
| `source_message_id` | int \| None | 从对话创建时的消息 ID |
| `fire_count`、`snooze_count` | int | 累计触发、推迟次数 |
| `last_fired_at`、`completed_at`、`cancelled_at` | datetime \| None | — |

`next_fire_at` 永远由领域对象的方法算出来，不允许在用例或仓储里直接赋值。

### 2.2 状态

| 状态 | 含义 | `next_fire_at` |
|---|---|---|
| `active` | 等待到点（包括被推迟、等待推迟时间到） | 有值 |
| `fired` | 单次提醒已推送，等你处理（完成或推迟） | 空 |
| `missed` | 单次提醒到点时服务停机超过 24 小时，没有推送 | 空 |
| `done` | 单次提醒已完成；或重复提醒的系列已经自然结束（UNTIL / COUNT 用完） | 空 |
| `cancelled` | 已取消（删除接口也是取消，保留历史） | 空 |

总方案 §4.5 只列了四种状态，`missed` 是对「超过 24 小时的标记为错过、在提醒页列出」的落地。

重复提醒只会处于 `active`、`done`、`cancelled` 三种状态：每次到点推送后直接推进到下一次，保持 `active`。对某一次的「完成」「推迟」记在 `reminder_fires` 上，不改提醒本身的状态（推迟会设置 `snooze_until`）。

```mermaid
stateDiagram-v2
    [*] --> active: 创建
    active --> fired: 到点推送（单次，迟到 ≤ 24h）
    active --> missed: 到点时已迟到 > 24h（单次）
    active --> active: 到点推送（重复，推进到下一次）\n推迟（重复）\n修改时间
    fired --> active: 推迟 / 修改时间
    missed --> active: 推迟 / 修改时间
    active --> done: 完成（单次）\n系列结束（重复）
    fired --> done: 完成
    missed --> done: 完成
    active --> cancelled: 取消
    fired --> cancelled: 取消
    missed --> cancelled: 取消
    done --> [*]
    cancelled --> [*]
```

### 2.3 操作与状态的对应

| 操作 | 允许的状态 | 单次提醒的结果 | 重复提醒的结果 |
|---|---|---|---|
| 修改时间 / 规则（`reschedule`） | active、fired、missed | 新时间写入 `anchor_at`、`due_at`，清空推迟，回到 `active` | 新的 `anchor_at`、`rrule`，`due_at` 取第一个不早于现在的那次，清空推迟 |
| 修改标题 / 备注 | 除 cancelled 外 | 只改文字 | 只改文字 |
| 推迟（`snooze`） | fired、missed；重复提醒要有一次「最近 24 小时内已推送、未处理」的触发 | `snooze_until` = 推迟时间，回到 `active` | 设置 `snooze_until`、`snoozed_occurrence_at`，`next_fire_at` = `min(due_at, snooze_until)` |
| 完成（`complete`） | active、fired、missed | → `done`；还没到点就完成也可以（提前做完了） | 不改状态；把对应的那次触发标记为完成；如果推迟的正是这一次，清空推迟 |
| 取消（`cancel`） | active、fired、missed | → `cancelled` | → `cancelled`（结束整个系列） |
| 到点（`fire`） | active，且 `next_fire_at <= now` | 见 2.4 | 见 2.4 |

单次提醒还没到点（`active` 且没触发过）时不能推迟，返回 `REMINDER_NOT_ACTIVE`，提示「还没到点的提醒请直接修改时间」。

### 2.4 到点规则（`fire`）

两个常量写在领域模块里：

```python
MISSED_AFTER = timedelta(hours=24)     # 迟到超过它就算错过，不推送
LATE_NOTE_AFTER = timedelta(minutes=2) # 迟到超过它，推送正文注明「迟到 x 分钟」
```

**单次提醒**（`next_fire_at <= now`）：

1. 这次对应的计划时间 `occurrence_at` = 推迟中则 `snooze_until`，否则 `due_at`；`late = now - occurrence_at`。
2. `late <= MISSED_AFTER`：结果为「推送」，状态 → `fired`，`fire_count += 1`，`last_fired_at = now`，清空推迟。
3. `late > MISSED_AFTER`：结果为「错过」，状态 → `missed`，不推送。

**重复提醒**：应用层先通过 `RecurrenceCalculator` 算出一个 `RecurrenceWindow` 交给领域对象：

```python
@dataclass(frozen=True)
class RecurrenceWindow:
    latest_due: datetime | None   # (due_at, now] 区间里最晚的一次计划时间（含 due_at 本身）
    skipped: int                  # 区间里比 latest_due 更早、被跳过的次数
    next_after_now: datetime | None  # 严格晚于 now 的下一次；None 表示系列结束
```

1. 如果是推迟的那一次到点（`snooze_until <= now` 且 `snooze_until <= due_at`）：按单次规则判断推送或错过，`occurrence_at = snoozed_occurrence_at`，清空推迟，`due_at` 不变。
2. 否则是计划的那次到点：
   - `late = now - latest_due`。`late <= MISSED_AFTER` 时推送 `latest_due` 这一次；更早的 `skipped` 次不补发，只在触发记录里计数。
   - `late > MISSED_AFTER`（停机很久，最近一次也超过 24 小时）时不推送，记一条「错过」，`skipped` 计入全部错过的次数。
   - 有推迟没到点、但新一次已经到了：旧一次的推迟作废（清空 `snooze_until`），以新一次为准。
   - `due_at = next_after_now`；为 `None` 时状态 → `done`（系列结束）。
3. 不管停机多久，一个重复提醒一次 `fire` 最多推送一条，不会刷屏。

`fire` 返回：

```python
@dataclass(frozen=True)
class FireOutcome:
    kind: Literal["scheduled", "snoozed", "missed"]   # 计划的那次 / 推迟的那次 / 错过
    occurrence_at: datetime
    late: timedelta
    skipped: int
    deliver: bool                                     # missed 时为 False
```

### 2.5 领域对象骨架

```python
# reminders/domain/model.py
class ReminderStatus(StrEnum):
    ACTIVE = "active"
    FIRED = "fired"
    MISSED = "missed"
    DONE = "done"
    CANCELLED = "cancelled"

@dataclass
class Reminder:
    id: ReminderId | None
    title: str
    note: str | None
    status: ReminderStatus
    timezone: str
    anchor_at: datetime
    rrule: str | None
    due_at: datetime | None
    snooze_until: datetime | None
    snoozed_occurrence_at: datetime | None
    next_fire_at: datetime | None
    source: ReminderSource
    source_record_id: int | None
    source_message_id: int | None
    fire_count: int = 0
    snooze_count: int = 0
    last_fired_at: datetime | None = None
    completed_at: datetime | None = None
    cancelled_at: datetime | None = None

    @property
    def recurring(self) -> bool:
        return self.rrule is not None

    @classmethod
    def new(cls, *, title: str, note: str | None, timezone: str, anchor_at: datetime,
            rrule: str | None, first_due: datetime | None, source: ReminderSource,
            source_record_id: int | None, source_message_id: int | None,
            now: datetime) -> "Reminder":
        """first_due：单次提醒传 anchor_at；重复提醒传第一个不早于 now 的计划时间。"""
        ...  # 校验标题长度、first_due 不为 None（否则 ReminderInPastError），调用 _recompute()

    def fire(self, now: datetime, window: RecurrenceWindow | None) -> FireOutcome: ...
    def snooze(self, until: datetime, now: datetime, occurrence_at: datetime) -> None: ...
    def complete(self, now: datetime) -> None: ...           # 单次提醒
    def cancel(self, now: datetime) -> None: ...
    def reschedule(self, *, anchor_at: datetime, rrule: str | None, timezone: str,
                   first_due: datetime | None, now: datetime) -> None: ...
    def retitle(self, title: str | None, note: str | None) -> None: ...

    def _recompute(self) -> None:
        """根据 status、due_at、snooze_until 重新算 next_fire_at，是唯一写 next_fire_at 的地方。"""
        if self.status is not ReminderStatus.ACTIVE:
            self.next_fire_at = None
            return
        candidates = [t for t in (self.due_at, self.snooze_until) if t is not None]
        self.next_fire_at = min(candidates)  # active 时至少有一个，否则是程序错误
```

领域异常（`domain/errors.py`）：`ReminderNotFoundError`、`ReminderInPastError`、`InvalidRecurrenceError`、`ReminderNotActiveError`。

### 2.6 重复规则：`RecurrenceCalculator` 端口

```python
# reminders/app/ports.py
class RecurrenceCalculator(Protocol):
    async def validate(self, rule: str, anchor_at: datetime, timezone: str, now: datetime) -> None:
        """不合法时抛 InvalidRecurrenceError（带给人看的原因）。"""
    async def first_due(self, rule: str, anchor_at: datetime, timezone: str,
                        not_before: datetime) -> datetime | None: ...
    async def window(self, rule: str, anchor_at: datetime, timezone: str,
                     due_at: datetime, now: datetime) -> RecurrenceWindow: ...
```

实现（`adapters/rrule.py`，dateutil）：

- **按墙上时间展开**：把 `anchor_at` 转成 `ZoneInfo(timezone)` 的本地时间作为 DTSTART 传给 `dateutil.rrule.rrulestr`，展开出的每个时间保持本地时区，再转回 UTC。这样「每天 9 点」在夏令时切换前后都是当地 9 点。
- **不存在的时刻**（夏令时开始时跳过的那一小时，比如纽约 2026-03-08 02:30）：按 Python 时区的默认规则（`fold=0`）换算，结果会落到跳过后的时间，实际推送顺延约 1 小时；**重复的时刻**（夏令时结束时回拨的那一小时）取第一次。`Asia/Shanghai` 没有夏令时，不受影响。
- **校验**（`validate`），任一不满足抛 `InvalidRecurrenceError`：
  1. 只接受一条 RRULE（不含 `DTSTART`、`EXDATE`、`RDATE`、换行），必须有 `FREQ`；
  2. 不接受 `FREQ=SECONDLY`，也不接受 `BYSECOND` 中出现非 0 的值；
  3. 时区名能被 `zoneinfo.ZoneInfo` 加载；
  4. 从 `max(anchor_at, now)` 起 5 年内至少有一次（挡住「2 月 30 日」这类永远不会发生的规则，也避免展开时一直扫到 9999 年）；
  5. 取接下来最多 10 次，相邻两次间隔都不小于 1 分钟。
- **`window` 的开销**：停机很久的分钟级规则可能在区间里展开出大量次数。只需要最后一次和总数，用 `rrule.between(due_at, now, inc=True)` 遍历计数时设上限 10 000 次，超过就从 `now - MISSED_AFTER` 处重新开始取最后一次，`skipped` 记为「≥ 10000」的近似值（写触发记录时存 10000）。
- dateutil 的调用是纯计算，开销很小，直接在事件循环里执行，不需要放线程。

**农历规则**（2026-12-10 增加，`adapters/lunar.py`）。规则里带 `RSCALE=CHINESE` 时不走 dateutil，按 RFC 7529 的写法自己展开，农历换算用 borax（MIT 协议，查表，覆盖农历 1900–2100 年；和另一个库 lunar-python 对比过 1901–2088 年的每个农历月，结果一致）。为什么要有：录入「外婆生日是农历十一月初二，每年提醒我」时，模型只能把它换成某个公历日期按年重复，明年就错了。

| 写法 | 含义 |
|---|---|
| `FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=2` | 每年农历十一月初二 |
| `BYMONTH=4L` | 闰四月；不带 `L` 的只匹配当年的正常月份 |
| `BYMONTH=12;BYMONTHDAY=-1` | 除夕（腊月最后一天）；`BYMONTHDAY` 可以是 1–30 或 -1 到 -29 |
| `FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=1,15` | 每月初一、十五，闰月也算一个月 |
| `SKIP=BACKWARD` / `FORWARD` / `OMIT` | 当年（当月）没有那一天时：提前到当月最后一天、同一个月的正常月份 / 顺延到下个月初一、下一个月 / 这次跳过 |

- 只支持 `FREQ=YEARLY`（必须写 `BYMONTH` 和 `BYMONTHDAY`）和 `FREQ=MONTHLY`（必须写 `BYMONTHDAY`，不能写 `BYMONTH`）；另外可以用 `INTERVAL`、`COUNT`、`UNTIL`、`BYHOUR`、`BYMINUTE`（各一个值）、`SKIP`，其它字段报 `InvalidRecurrenceError`。
- **`SKIP` 缺省按 `BACKWARD`**（RFC 7529 的缺省是 `OMIT`）：三十遇到小月就提前到二十九，闰月生日在没有闰月的年份按正常月份提醒。提醒宁可提前一天，也别漏掉。
- **`anchor_at` 只决定钟点和最早从什么时候开始**：日期由规则算出，早于 `anchor_at` 的不算。模型不必自己把农历换算成公历（它常常算错），填今天（或明天）的那个钟点即可；回复用户时以返回的 `nextFireAt` 为准。
- 农历日期按提醒时区的本地日期计算。校验同样要求 5 年内至少有一次；展开到农历 2100 年为止。
- 中文描述（`domain/recurrence_label.py`）：「每年农历十一月初二 08:00」「每月农历初一、十五 06:00」「每年除夕 20:00」。

### 2.7 推迟选项

`snooze` 接口接受预设或自定义时间，换算在应用层完成（用提醒自己的 `timezone`）：

| 选项 | 推迟到 |
|---|---|
| `10m` | now + 10 分钟 |
| `1h` | now + 1 小时 |
| `tonight` | 今天 20:00；已经过了 20:00 则同 `1h` |
| `tomorrow-morning` | 明天 09:00（小时可配，见 §7） |
| `custom` | 请求里的 `until`，必须晚于 now 30 秒且不超过 30 天 |

### 2.8 提前提醒

2026-12-10 增加。用户记了「爸爸、妈妈、老婆的农历生日，每人提前一个月、一周、当天早上 8 点提醒」，结果只建了当天的提醒：一条提醒只能在一个时间点响，提前的要求只写进了备注；拆成 9 条又会超过「每条记录最多自动建 3 条」。

**做法**：一条提醒带一组提前量 `advance`（如 30 天、7 天），每一次计划时间之前各提醒一次，正式那次照常提醒。列表里还是一条提醒，改了日期提前提醒跟着变。

- **提前量**：1 分钟到 366 天，整分钟，最多 5 个，去重后从大到小存（`normalize_advance`）。接口、工具里写 ISO 8601 时长（`P30D`、`P1W`、`PT2H`），只接受周、天、小时、分钟；「一个月」写 `P30D`。
- **`notice_at`**：当前这一次（`due_at`）还没发的、最早的那次提前提醒。`next_fire_at = min(下一次正式提醒, notice_at)`；对外的 `nextFireAt` 仍是正式那次（`Reminder.next_reminder_at`），提前提醒另给 `nextNoticeAt`。
- **何时算**：新建、改时间或规则、改提前量时，取晚于现在的第一次（已经过去的不补发，如创建时离生日只剩 25 天，提前 30 天那次直接跳过）；重复提醒正式那次推完、`due_at` 前进后，按下一次重新算。
- **到点**（`fire` 里最先判断）：`notice_at` 到了、正式那次还没到、也没有更早的推迟时，发提前提醒：触发记录 `kind = 'advance'`、`occurrence_at` 是正式那次的时间、`lead_seconds` 是提前量；**不改状态**（单次提醒发完提前提醒仍是 `active`）。停机错过了好几次只发最近的一次（`skipped_count` 记前面的）；迟到超过 24 小时不推送、触发记录记 `skipped`，也不算进「停机期间错过了 N 个提醒」的汇总。正式那次也到了时，没发的提前提醒直接作废。
- **推送**：标题「还有 1 周：爸爸生日」，正文从正式那次写起「5 月 5 日 周三 08:00 · 每年农历三月廿九 08:00 · 来自记录 #4」；不带按钮（「完成」会把单次提醒整条结束，「10 分钟后」对提前提醒没有意义），`urgency = normal`。
- **完成 / 推迟**：在 App 里对提前提醒点「完成」：单次提醒整条完成（提前办完了，正式那次不再提醒），重复提醒只标记这一次已处理；提前提醒不能推迟（`REMINDER_NOT_ACTIVE`）。
- **去重**：部分唯一索引 `reminder_fires_advance_uniq (reminder_id, occurrence_at, lead_seconds) WHERE kind = 'advance'`。
- **农历规则的日期**（同日加固）：规则带 `RSCALE` 时，晚于现在的 `fire_at` 挪到今天的同一钟点再算（`lunar_anchor`）。模型自己换算的农历日期常常不准，算晚了会把今年那次跳过；只在新建或改了时间、规则时处理。
- **预览**：`PreviewReminder`（导出名 `preview_reminder`）和 `CreateReminder` 共用 `app/_schedule.py` 的 `first_schedule`，按同一套规则算出第一次提醒的时间但不保存。records 的提醒建议卡片显示它，卡片上的时间和采纳后创建的提醒一致（模型把爸爸的农历三月廿九算成 4 月 25 日时，卡片显示 5 月 5 日）。

---

## 3. 数据表

依赖平台层迁移先创建的 `notify_wakeup()` 函数；本领域的迁移只创建表和触发器。触发器 SQL 与总方案 §4.9 和平台层文档保持一致，不要改名。

```sql
CREATE TABLE reminders (
  id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  title                 text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
  note                  text CHECK (note IS NULL OR char_length(note) <= 2000),
  status                text NOT NULL
                        CHECK (status IN ('active', 'fired', 'missed', 'done', 'cancelled')),
  timezone              text NOT NULL,
  anchor_at             timestamptz NOT NULL,
  rrule                 text,
  due_at                timestamptz,
  snooze_until          timestamptz,
  snoozed_occurrence_at timestamptz,
  next_fire_at          timestamptz,
  source                text NOT NULL CHECK (source IN ('chat', 'capture', 'manual')),
  source_record_id      bigint,          -- 不建外键：records 属于另一个领域，且记录是软删除
  source_message_id     bigint,          -- 同上
  fire_count            integer NOT NULL DEFAULT 0,
  snooze_count          integer NOT NULL DEFAULT 0,
  last_fired_at         timestamptz,
  completed_at          timestamptz,
  cancelled_at          timestamptz,
  created_at            timestamptz NOT NULL DEFAULT now(),
  updated_at            timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT reminders_next_fire_iff_active
    CHECK ((status = 'active') = (next_fire_at IS NOT NULL)),
  CONSTRAINT reminders_snooze_pair
    CHECK ((snooze_until IS NULL) = (snoozed_occurrence_at IS NULL))
);

-- worker 找最近一个要处理的提醒、认领到点的提醒
CREATE INDEX reminders_next_fire_idx ON reminders (next_fire_at) WHERE status = 'active';
-- 提醒页分组列表
CREATE INDEX reminders_status_due_idx ON reminders (status, due_at);
-- 记录卡片上展示 / 撤销由这条记录识别出的提醒
CREATE INDEX reminders_source_record_idx ON reminders (source_record_id)
  WHERE source_record_id IS NOT NULL;

CREATE TRIGGER reminders_wakeup
  AFTER INSERT OR DELETE OR UPDATE OF next_fire_at, status ON reminders
  FOR EACH STATEMENT EXECUTE FUNCTION notify_wakeup();

CREATE TABLE reminder_fires (
  id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reminder_id           bigint NOT NULL REFERENCES reminders (id),
  kind                  text NOT NULL CHECK (kind IN ('scheduled', 'snoozed', 'missed')),
  occurrence_at         timestamptz NOT NULL,   -- 这一次的计划时间
  fired_at              timestamptz NOT NULL,   -- 实际处理时间
  late_seconds          integer NOT NULL DEFAULT 0,
  skipped_count         integer NOT NULL DEFAULT 0,
  delivery_status       text NOT NULL
                        CHECK (delivery_status IN ('pending', 'sent', 'failed', 'skipped')),
  delivery_attempted_at timestamptz,            -- 防止多个 worker 重复补投
  delivered             integer NOT NULL DEFAULT 0,  -- 成功送达的设备数
  failed                integer NOT NULL DEFAULT 0,  -- 失败的设备数
  ack_action            text CHECK (ack_action IN ('complete', 'snooze')),
  acked_at              timestamptz,
  created_at            timestamptz NOT NULL DEFAULT now()
);

-- 同一个提醒的同一次计划时间只会有一条「计划触发」记录：重复触发的最后一道防线
CREATE UNIQUE INDEX reminder_fires_scheduled_uniq
  ON reminder_fires (reminder_id, occurrence_at) WHERE kind = 'scheduled';
CREATE INDEX reminder_fires_pending_idx
  ON reminder_fires (fired_at) WHERE delivery_status = 'pending';
CREATE INDEX reminder_fires_reminder_idx ON reminder_fires (reminder_id, fired_at DESC);

CREATE TABLE push_subscriptions (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  endpoint         text NOT NULL UNIQUE,
  p256dh           text NOT NULL,
  auth             text NOT NULL,
  expiration_time  timestamptz,
  user_agent       text,
  device_label     text,                    -- 例如「iPhone」「Mac Chrome」，由前端根据 UA 生成
  failure_count    integer NOT NULL DEFAULT 0,  -- 连续失败次数，成功一次清零
  last_ok_at       timestamptz,
  last_error_at    timestamptz,
  last_error       text,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now()
);
```

`reminder_fires` 是总方案 §6.1 那张表的扩展：增加了 `kind`、`occurrence_at`、`skipped_count`、`delivery_status`、`ack_action` 等列，用来区分推迟、错过，以及记录你对每次提醒的反应（Phase 2 自适应提醒时间的原料）。

---

## 4. reminders 用例

### 4.1 端口

```python
# reminders/app/ports.py
class ReminderRepository(Protocol):
    async def add(self, reminder: Reminder) -> Reminder: ...
    async def get(self, reminder_id: ReminderId, *, for_update: bool = False) -> Reminder: ...
    async def save(self, reminder: Reminder) -> None: ...
    async def list(self, query: ReminderQuery) -> Page[Reminder]: ...
    async def claim_due(self, now: datetime, limit: int) -> list[Reminder]:
        """status='active' AND next_fire_at <= now，按 next_fire_at 排序，FOR UPDATE SKIP LOCKED。"""
    async def next_fire_at(self) -> datetime | None:
        """SELECT min(next_fire_at) FROM reminders WHERE status = 'active'"""
    async def add_fire(self, fire: ReminderFire) -> ReminderFire: ...
    async def get_fire(self, fire_id: int, *, for_update: bool = False) -> ReminderFire: ...
    async def latest_unacked_fire(self, reminder_id: ReminderId, since: datetime) -> ReminderFire | None: ...
    async def save_fire(self, fire: ReminderFire) -> None: ...
    async def claim_stale_pending_fires(self, older_than: datetime, limit: int) -> list[ReminderFire]:
        """delivery_status='pending' 且 delivery_attempted_at 为空或早于 older_than，FOR UPDATE SKIP LOCKED。"""

class Notifier(Protocol):
    async def notify(self, notification: Notification) -> DeliveryReport: ...

class Clock(Protocol):
    def now(self) -> datetime: ...   # 带时区的 UTC 时间

class EventLog(Protocol):
    async def append(self, type: str, subject_type: str, subject_id: str, data: Mapping[str, object]) -> None: ...

class UnitOfWork(Protocol):
    reminders: ReminderRepository
    events: EventLog
    async def __aenter__(self) -> Self: ...
    async def __aexit__(self, *exc_info: object) -> None: ...
    async def commit(self) -> None: ...
```

`EventLog` 由平台层的实现注入，写在同一个数据库事务里：提醒状态和事件要么一起提交，要么一起回滚。

`Notification`、`DeliveryReport` 是 reminders 自己定义的数据类（不 import notifications 的类型）：

```python
@dataclass(frozen=True)
class NotificationAction:
    action: str      # "complete" | "snooze-10m"
    title: str

@dataclass(frozen=True)
class Notification:
    title: str
    body: str
    url: str                       # 例如 "/reminders/45"
    tag: str                       # 例如 "reminder-45"
    kind: str                      # "reminder" | "reminder-missed"
    reminder_id: str | None
    fire_id: str | None
    actions: tuple[NotificationAction, ...]
    ttl_seconds: int
    urgency: Literal["very-low", "low", "normal", "high"]

@dataclass(frozen=True)
class DeliveryReport:
    delivered: int
    failed: int
    removed: int     # 因失效被删除的订阅数
```

### 4.2 CreateReminder

```python
@dataclass(frozen=True)
class CreateReminderCommand:
    title: str
    fire_at: datetime            # 带时区；重复提醒时是第一次（DTSTART）
    note: str | None = None
    rrule: str | None = None
    timezone: str | None = None  # 为空用 user.timezone
    source: ReminderSource = "manual"
    source_record_id: int | None = None
    source_message_id: int | None = None
```

流程：

1. `now = clock.now()`；时区为空时取用户时区（由组合根注入的配置读取函数提供，app 不直接读 settings）。
2. `fire_at` 必须带时区，否则 `INVALID_ARGUMENT`。
3. 单次提醒：`fire_at < now - 60s` → `ReminderInPastError`；`now - 60s <= fire_at <= now` 视为「现在」，下一轮唤醒立即推送（容忍模型和时钟的几十秒误差）。
4. 重复提醒：`await recurrence.validate(...)`；`first_due = await recurrence.first_due(rrule, fire_at, tz, not_before=now)`，为 `None`（规则已经没有未来的次数）→ `ReminderInPastError`。
5. `Reminder.new(...)` → `uow.reminders.add` → 事件 `reminders.reminder.created`（`{source, recurring, nextFireAt}`）→ 提交。
6. 返回 `ReminderView`（见 §6 的 DTO）。提交后触发器唤醒 worker，worker 重算最近截止时间。

三个调用方：

| 调用方 | `source` | 说明 |
|---|---|---|
| 提醒页手动新建（`POST /reminders`） | `manual` | — |
| assistant 的 `ReminderBook.create` | `chat` | 带 `source_message_id`；本轮 SSE 发 `reminder` 事件 |
| records 的 `ReminderScheduler.schedule` | `capture` | 带 `source_record_id`；记录卡片上的「撤销」调用 `CancelReminder(reason="undo")` |

### 4.3 UpdateReminder

`PATCH` 语义，只改传了的字段。`fire_at`、`rrule`、`timezone` 任一变化走 `reminder.reschedule(...)`（重新校验、重新算 `first_due`，清空推迟，状态回到 `active`）；只改 `title` / `note` 走 `retitle`。`rrule` 显式传 `null` 表示改成单次提醒，此时必须同时给出 `fire_at`。事件 `reminders.reminder.updated`（`{fields: [...]}`）。

### 4.4 SnoozeReminder

```python
@dataclass(frozen=True)
class SnoozeReminderCommand:
    reminder_id: ReminderId
    option: Literal["10m", "1h", "tonight", "tomorrow-morning", "custom"]
    until: datetime | None = None      # option=custom 时必填
    fire_id: int | None = None         # 从通知按钮来时带上
```

1. `get(for_update=True)`；确定要推迟的是哪一次触发：有 `fire_id` 用它，否则取最近 24 小时内最后一条未处理的触发（`latest_unacked_fire`）。单次提醒在 `fired` / `missed` 状态时允许没有触发记录（例如 `missed` 的那条只有 `kind='missed'` 记录）。
2. 找不到可推迟的触发，或状态是 `done` / `cancelled` → `ReminderNotActiveError`。
3. 按 §2.7 算出 `until`，`reminder.snooze(until, now, occurrence_at=fire.occurrence_at)`；`snooze_count += 1`。
4. 触发记录 `ack_action='snooze'`、`acked_at=now`。
5. 事件 `reminders.reminder.snoozed`（`{option, until, fireId}`）。

**幂等**：同一个 `fire_id` 已经是 `ack_action='snooze'` 时，直接返回当前状态，不再推迟一次（通知按钮可能被点两次，或者 Service Worker 失败后页面又补做了一次）。

### 4.5 CompleteReminder

```python
@dataclass(frozen=True)
class CompleteReminderCommand:
    reminder_id: ReminderId
    fire_id: int | None = None
```

- 单次提醒：`reminder.complete(now)` → `done`；如果有对应触发记录，标 `ack_action='complete'`。
- 重复提醒：找到要完成的那次触发（规则同推迟）；找不到时也返回成功（完成一个还没到的「这一次」没有意义，什么都不做）。如果 `snoozed_occurrence_at` 正是这一次，清空推迟。
- 事件 `reminders.reminder.completed`（`{fireId, secondsAfterFire}`）：从推送到点完成隔了多久，是 Phase 2 学习你作息的原料。
- 幂等：已经 `done` 的单次提醒、已经 `complete` 的触发再完成一次，直接返回成功。

### 4.6 CancelReminder

```python
@dataclass(frozen=True)
class CancelReminderCommand:
    reminder_id: ReminderId
    reason: Literal["user", "undo", "chat"] = "user"
```

`reason="undo"` 表示你撤销了一条自动识别出来的提醒，这是 Phase 1 反馈调优的重要信号（总方案 §7.2），事件 `reminders.reminder.cancelled` 的 data 里带上 `reason` 和 `source`。已取消的再取消直接返回成功。

### 4.7 ListReminders

```python
@dataclass(frozen=True)
class ReminderQuery:
    group: Literal["upcoming", "recurring", "attention", "history"] | None = None
    statuses: tuple[ReminderStatus, ...] = ()
    due_from: datetime | None = None
    due_to: datetime | None = None
    source_record_id: int | None = None
    page: int = 1
    page_size: int = 20
```

| `group` | 条件 | 排序 | 用在哪 |
|---|---|---|---|
| `attention` | 单次，`fired` 或 `missed` | `due_at` 升序 | 提醒页顶部「待处理」 |
| `upcoming` | 单次，`active` | `next_fire_at` 升序 | 「即将到来」 |
| `recurring` | 重复，`active` | `next_fire_at` 升序 | 「重复」 |
| `history` | `done` 或 `cancelled` | `updated_at` 降序 | 「已完成」 |

不传 `group` 时按 `statuses`、时间范围过滤，供 assistant 的 `list_reminders` 工具使用（例如「我明天有什么提醒」→ `statuses=(active,)`、`due_from/due_to` 为明天的起止）。

### 4.8 FireDueReminders

worker 唤醒循环每一轮调用一次：`await fire_due(now)`。核心约束：**事务里不调用外部 HTTP**，所以拆成三段，并用 `reminder_fires.delivery_status` 做发件箱，保证进程在两段之间崩溃也不会丢推送。

```mermaid
sequenceDiagram
    participant W as worker 唤醒循环
    participant F as FireDueReminders
    participant DB as PostgreSQL
    participant N as Notifier → notifications
    W->>F: fire_due(now)
    F->>DB: 补投：认领 2 分钟前还 pending 的触发记录
    loop 每批最多 50 条
        F->>DB: BEGIN；claim_due(now, 50) FOR UPDATE SKIP LOCKED
        F->>F: reminder.fire(now, window) → FireOutcome
        F->>DB: 写 reminder_fires（pending / skipped）、更新 reminders、写事件；COMMIT
        F->>N: 逐条 notify（事务外）
        N-->>F: DeliveryReport
        F->>DB: BEGIN；更新 delivery_status、delivered、failed；COMMIT
    end
    F-->>W: FireReport（推送数、错过数）
    W->>DB: NextDueTime：min(next_fire_at)
```

```python
class FireDueReminders:
    BATCH = 50

    async def __call__(self, now: datetime) -> FireReport:
        report = FireReport()
        await self._redeliver_stale(now, report)
        while True:
            async with self._uow as uow:
                due = await uow.reminders.claim_due(now, self.BATCH)
                plans: list[tuple[Reminder, ReminderFire]] = []
                for reminder in due:
                    window = None
                    if reminder.recurring and not reminder.is_snooze_due(now):
                        window = await self._recurrence.window(
                            reminder.rrule, reminder.anchor_at, reminder.timezone,
                            reminder.due_at, now)
                    outcome = reminder.fire(now, window)
                    fire = await uow.reminders.add_fire(ReminderFire.from_outcome(reminder, outcome, now))
                    await uow.reminders.save(reminder)
                    await uow.events.append(
                        "reminders.reminder.missed" if not outcome.deliver else "reminders.reminder.fired",
                        "reminder", str(reminder.id), outcome.as_event_data(fire.id))
                    if outcome.deliver:
                        plans.append((reminder, fire))
                    else:
                        report.missed += 1
                await uow.commit()
            for reminder, fire in plans:
                await self._deliver(reminder, fire, now, report)
            if len(due) < self.BATCH:
                break
        if report.missed:
            await self._notify_missed_summary(report.missed, now)
        return report
```

要点：

- **认领**：`SELECT ... WHERE status = 'active' AND next_fire_at <= $now ORDER BY next_fire_at LIMIT 50 FOR UPDATE SKIP LOCKED`。提醒的推进和触发记录的插入在同一个事务里提交，另一个 worker 认领时要么看到已推进的状态，要么被锁跳过。
- **唯一索引兜底**：万一逻辑出错导致同一次计划时间被处理两次，`reminder_fires_scheduled_uniq` 会让第二次插入失败，整个事务回滚，记错误日志。
- **投递**（`_deliver`）：组装 `Notification`（§4.10），`await notifier.notify(...)`，结果写回 `delivery_status`：`delivered > 0` → `sent`；否则 → `failed`。`notifications.push.*` 事件由 notifications 领域自己写，reminders 不重复写。
- **补投**（`_redeliver_stale`）：认领 `delivery_status='pending'` 且 `delivery_attempted_at` 为空或早于 2 分钟前的触发记录，先把 `delivery_attempted_at` 设为 now 并提交（防止另一个 worker 同时补投），再投递。`fired_at` 早于 24 小时前的不再投递，直接标 `failed`。正常流程里 pending 只存在几秒钟，所以留下来的 pending 只可能来自进程崩溃。
- **错过汇总**：这一轮出现了错过（一般是服务停机很久之后的第一轮），额外发一条汇总通知：标题「停机期间错过了 N 个提醒」，`url` 为 `/reminders?group=attention`，`tag` 为 `reminder-missed`，`data.kind` 为 `reminder-missed`。

### 4.9 NextDueTime

```python
class NextDueTime:
    async def __call__(self) -> datetime | None:
        async with self._uow as uow:
            return await uow.reminders.next_fire_at()
```

走 `reminders_next_fire_idx` 部分索引，是一次索引查找。worker 把它和任务队列、定时任务的下一个时间取最小值作为睡眠截止时间。补投不参与截止时间计算：pending 只会在崩溃后出现，而 worker 启动时一定会先跑一轮 `FireDueReminders`。

### 4.10 推送内容

单次 / 重复提醒到点时：

| 字段 | 内容 |
|---|---|
| `title` | `提醒：{title}`，超过 60 字截断加「…」 |
| `body` | 用提醒时区显示的计划时间 `HH:MM`；迟到超过 2 分钟加「· 迟到 {n} 分钟」（超过 60 分钟显示「迟到 {h} 小时 {m} 分钟」）；重复提醒加「· {重复规则的中文描述}」；有来源记录加「· 来自记录 #{id}」。各段用「 · 」连接，总长不超过 200 字 |
| `url` | `/reminders/{id}` |
| `tag` | `reminder-{id}`：同一提醒的新通知替换旧通知 |
| `data` | `{kind: "reminder", reminderId, fireId}` |
| `actions` | `[{action: "complete", title: "完成"}, {action: "snooze-10m", title: "10 分钟后"}]` |
| TTL | 86400 秒：手机离线时推送服务最多保留 24 小时，和「迟到 24 小时内照常推送」一致 |
| urgency | `high` |

`data.fireId` 是对共用约定第 7 节载荷的补充（约定里的 `data` 只有 `kind` 和 `reminderId`），通知按钮回调时用它精确定位是哪一次。

重复规则的中文描述由 `adapters/api` 里的一个格式化函数生成，只覆盖常见形式：`FREQ=DAILY` →「每天 09:00」、`FREQ=WEEKLY;BYDAY=MO,WE` →「每周一、三 09:00」、`FREQ=MONTHLY;BYMONTHDAY=1` →「每月 1 日 09:00」、`FREQ=YEARLY` →「每年 3 月 8 日」、带 `INTERVAL` 的 →「每 2 周……」。其它形式显示「自定义重复」。

---

## 5. notifications 领域

### 5.1 模型与端口

```python
# notifications/domain/model.py
@dataclass
class PushSubscription:
    id: SubscriptionId | None
    endpoint: str
    p256dh: str
    auth: str
    expiration_time: datetime | None
    user_agent: str | None
    device_label: str | None
    failure_count: int = 0
    last_ok_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None

    def record_success(self, now: datetime) -> None:
        self.failure_count = 0
        self.last_ok_at = now

    def record_failure(self, now: datetime, error: str) -> None:
        self.failure_count += 1
        self.last_error_at = now
        self.last_error = error[:500]

    @property
    def unhealthy(self) -> bool:
        return self.failure_count >= 5
```

```python
# notifications/app/ports.py
@dataclass(frozen=True)
class PushResult:
    ok: bool
    status_code: int | None      # 网络错误时为 None
    gone: bool                   # 404 / 410：订阅已失效
    retry_after: float | None    # 429 / 5xx 时服务端给的等待秒数
    error: str | None

class PushSender(Protocol):
    async def send(self, subscription: PushSubscription, payload: bytes, *, vapid: VapidKeys,
                   ttl: int, urgency: str, topic: str | None) -> PushResult: ...

class VapidKeyStore(Protocol):
    async def get_or_create(self) -> VapidKeys: ...

class SubscriptionRepository(Protocol):
    async def upsert(self, subscription: PushSubscription) -> PushSubscription: ...
    async def get(self, subscription_id: SubscriptionId) -> PushSubscription: ...
    async def list_all(self) -> list[PushSubscription]: ...
    async def delete(self, subscription_id: SubscriptionId) -> None: ...
    async def save(self, subscription: PushSubscription) -> None: ...
    async def count(self) -> int: ...
```

### 5.2 VAPID 密钥

- 第一次需要时生成（`GetVapidPublicKey` 或第一次发送时调用 `get_or_create`），存进 `settings` 的 `notifications.vapid`：`{publicKey, privateKey, subject}`。
  - `publicKey`：未压缩的 P-256 公钥，base64url，前端用作 `applicationServerKey`。
  - `privateKey`：P-256 私钥，base64url（或 PEM，以 pywebpush 接受的格式为准）。
  - `subject`：`mailto:` 或 `https:` 地址，取环境变量 `CICADA_VAPID_SUBJECT`，没配就用 `CICADA_PUBLIC_ORIGIN`。两个都没配时返回 `PUSH_NOT_CONFIGURED`。
- 并发首次生成：`INSERT ... ON CONFLICT (key) DO NOTHING` 后再读一次，以库里的为准。
- 密钥生成用 pywebpush 依赖的 `py_vapid`，或直接用 `cryptography` 生成 P-256 密钥对后编码；具体函数以官方文档为准。
- **不自动轮换**：换了密钥，所有设备上的旧订阅都会失效，必须在每台设备上重新订阅。确实要换时提供命令 `cicada rotate-vapid`：生成新密钥、清空 `push_subscriptions`，提示你在各设备上重新打开推送开关。
- 私钥存在数据库里，会进入每日备份。备份文件的保护见部署文档。

### 5.3 Subscribe / Unsubscribe

- `Subscribe`：入参即浏览器 `PushSubscription.toJSON()` 的内容加设备名。按 `endpoint` upsert：已存在就更新密钥、UA、设备名，清零 `failure_count`。
  - `endpoint` 必须是 `https://`，并且通过 SSRF 检查（不是内网、回环地址；用鉴权与安全文档里的同一个校验函数）。服务端会向这个地址发 POST，不校验就成了一个 SSRF 入口。
  - 订阅总数上限 20。超出时删除 `last_ok_at` 最早的一条（事件 `notifications.subscription.removed`，`reason="limit"`）。
  - 事件 `notifications.subscription.created`（`{subscriptionId, deviceLabel}`）。
- `Unsubscribe`：按 ID 删除。不存在 → `PUSH_SUBSCRIPTION_NOT_FOUND`。事件 `notifications.subscription.removed`（`reason="user"`）。

### 5.4 SendNotification

```python
@dataclass(frozen=True)
class SendNotificationCommand:
    title: str
    body: str
    url: str
    tag: str
    data: Mapping[str, str]          # 至少含 kind；键名见共用约定第 7 节
    actions: tuple[tuple[str, str], ...] = ()   # (action, title)
    ttl_seconds: int = 3600
    urgency: Literal["very-low", "low", "normal", "high"] = "normal"
    subscription_ids: tuple[SubscriptionId, ...] | None = None   # None 表示发给全部设备
```

流程：

1. `vapid = await vapid_store.get_or_create()`；读出目标订阅（单独的读事务，马上提交）。
2. 组装载荷 JSON（§5.6），UTF-8 编码后检查不超过 3 KB（Web Push 加密后上限约 4 KB，留出余量）；超了就截断 `body`。
3. 对每个订阅并发调用 `sender.send(...)`（`asyncio.gather`，并发上限 5），`topic` 取 `tag`（只含字母、数字、`-`、`_`，不超过 32 个字符；不满足时不带 topic）。
4. 按结果处理：

   | 结果 | 处理 |
   |---|---|
   | 2xx | `record_success` |
   | 404 / 410 | 订阅失效：删除，事件 `notifications.subscription.removed`（`reason="gone"`） |
   | 429、5xx、网络错误、超时 | 最多再试 2 次，间隔取 `retry_after`（上限 5 秒）或 1 秒、3 秒；仍失败则 `record_failure` |
   | 其它 4xx（400 / 401 / 403 / 413） | 不重试，`record_failure`；401 / 403 通常是 VAPID 配置问题，记错误日志 |

5. 一个事务写回所有订阅的状态，再写一条事件：`delivered > 0` → `notifications.push.sent`，否则 → `notifications.push.failed`。data：`{kind, tag, delivered, failed, removed}`。
6. 返回 `DeliveryReport(delivered, failed, removed)`。

没有任何订阅时直接返回 `DeliveryReport(0, 0, 0)` 并写 `notifications.push.failed`（`reason="no_subscription"`），不报错：提醒照样进入 `fired`，在应用里能看到。

### 5.5 pywebpush 适配器

pywebpush 是同步库（基于 requests），在 `asyncio.to_thread` 里调用：

```python
# notifications/adapters/webpush.py
class PyWebPushSender:
    def __init__(self, timeout_seconds: float = 10.0) -> None:
        self._timeout = timeout_seconds

    async def send(self, subscription, payload, *, vapid, ttl, urgency, topic) -> PushResult:
        headers = {"Urgency": urgency}
        if topic:
            headers["Topic"] = topic
        try:
            await asyncio.to_thread(
                webpush,
                subscription_info={"endpoint": subscription.endpoint,
                                   "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth}},
                data=payload,
                vapid_private_key=vapid.private_key,
                vapid_claims={"sub": vapid.subject},
                ttl=ttl,
                headers=headers,
                timeout=self._timeout,
            )
        except WebPushException as err:
            return _to_result(err)          # 从 err.response 取状态码和 Retry-After
        except requests.RequestException as err:
            return PushResult(ok=False, status_code=None, gone=False, retry_after=None, error=str(err))
        return PushResult(ok=True, status_code=201, gone=False, retry_after=None, error=None)
```

- `Urgency`、`Topic`、`TTL` 是 Web Push 协议（RFC 8030）定义的请求头；pywebpush 的参数名（`ttl`、`headers`、`timeout`、`vapid_private_key`、`vapid_claims`）和加密方式默认值以官方文档为准，接入时核对。
- 适配器只把第三方异常转换成 `PushResult`，不往外抛 pywebpush 的异常。

### 5.6 载荷格式

严格按共用约定第 7 节：

```json
{
  "title": "提醒：给妈妈打电话",
  "body": "19:00 · 来自记录 #123",
  "url": "/reminders/45",
  "tag": "reminder-45",
  "data": { "kind": "reminder", "reminderId": "45", "fireId": "901" },
  "actions": [
    { "action": "complete", "title": "完成" },
    { "action": "snooze-10m", "title": "10 分钟后" }
  ]
}
```

| `data.kind` | 来源 | 说明 |
|---|---|---|
| `reminder` | 提醒到点 | 带 `reminderId`、`fireId` |
| `reminder-missed` | 停机后的错过汇总 | 无 actions |
| `test` | 测试推送 | 无 actions |

### 5.7 SendTestNotification

设置页「测试推送」：发一条 `title="测试推送"`、`body="收到这条说明推送正常 · {设备名}"`、`tag="test"`、TTL 60 秒、urgency `normal` 的通知。可以只发给当前设备（请求里带 `subscriptionId`）或全部设备。返回每台设备的结果，前端据此显示「已送达 / 失败原因」。

---

## 6. 接口

统一前缀 `/api/v1`，统一响应体 `{code, message, data, requestId}`，字段 camelCase。所有接口都需要登录（Cookie），写操作需要带防 CSRF 请求头（见鉴权与安全文档）。

### 6.1 提醒 DTO

```json
{
  "id": "45",
  "title": "给妈妈打电话",
  "note": null,
  "status": "active",
  "timezone": "Asia/Shanghai",
  "fireAt": "2026-12-08T11:00:00Z",
  "rrule": null,
  "recurrenceLabel": null,
  "dueAt": "2026-12-08T11:00:00Z",
  "nextFireAt": "2026-12-08T11:00:00Z",
  "snoozeUntil": null,
  "lastFiredAt": null,
  "source": "capture",
  "sourceRecordId": "123",
  "sourceMessageId": null,
  "fireCount": 0,
  "createdAt": "2026-12-07T08:12:03Z",
  "updatedAt": "2026-12-07T08:12:03Z"
}
```

`fireAt` 即 `anchor_at`（重复提醒是第一次的时间）。时间都是 UTC；前端用 `timezone` 显示当地时间。

### 6.2 提醒接口

| 方法与路径 | 请求体 / 参数 | 成功返回 `data` |
|---|---|---|
| `GET /reminders` | `group`、`status`（逗号分隔）、`dueFrom`、`dueTo`、`page`、`pageSize` | `{items: [Reminder], total, page, pageSize}` |
| `POST /reminders` | `{title, fireAt, note?, rrule?, timezone?}` | `Reminder`（HTTP 201） |
| `GET /reminders/{reminder_id}` | — | `Reminder` 加最近 10 条触发记录 `fires: [{id, kind, occurrenceAt, firedAt, lateSeconds, deliveryStatus, ackAction}]` |
| `PATCH /reminders/{reminder_id}` | `{title?, note?, fireAt?, rrule?, timezone?}` | `Reminder` |
| `DELETE /reminders/{reminder_id}` | — | `null`（实际是取消，保留历史） |
| `POST /reminders/{reminder_id}/complete` | `{fireId?}` | `Reminder` |
| `POST /reminders/{reminder_id}/snooze` | `{option, until?, fireId?}` | `Reminder` |

新建示例：

```http
POST /api/v1/reminders
Content-Type: application/json

{ "title": "周会", "fireAt": "2026-12-14T09:30:00+08:00", "rrule": "FREQ=WEEKLY;BYDAY=MO" }
```

```json
{
  "code": "OK",
  "message": "成功",
  "data": {
    "id": "46", "title": "周会", "status": "active", "timezone": "Asia/Shanghai",
    "fireAt": "2026-12-14T01:30:00Z", "rrule": "FREQ=WEEKLY;BYDAY=MO",
    "recurrenceLabel": "每周一 09:30", "nextFireAt": "2026-12-14T01:30:00Z", "...": "..."
  },
  "requestId": "req_7f3a"
}
```

推迟示例：

```json
{ "option": "tomorrow-morning", "fireId": "901" }
```

### 6.3 推送订阅接口

| 方法与路径 | 请求体 | 成功返回 `data` |
|---|---|---|
| `GET /push-subscriptions/vapid-public-key` | — | `{publicKey}` |
| `GET /push-subscriptions` | — | `{items: [{id, deviceLabel, createdAt, lastOkAt, lastErrorAt, lastError, unhealthy}], total, page, pageSize}` |
| `POST /push-subscriptions` | `{endpoint, expirationTime, keys: {p256dh, auth}, deviceLabel?}` | `{id, deviceLabel, createdAt}`（已存在时 HTTP 200，新建 201） |
| `DELETE /push-subscriptions/{subscription_id}` | — | `null` |
| `POST /push-subscriptions/test` | `{subscriptionId?}` | `{delivered, failed, removed, results: [{subscriptionId, ok, error}]}` |

`GET /push-subscriptions` 不在总方案 §4.2 的列表里，设置页展示「哪些设备开了推送、最近是否成功」需要它。

### 6.4 错误码

| 错误码 | HTTP | 场景 |
|---|---|---|
| `REMINDER_NOT_FOUND` | 404 | 提醒不存在 |
| `REMINDER_IN_PAST` | 400 | 单次提醒时间早于现在 60 秒以上；重复规则没有未来的次数 |
| `REMINDER_INVALID_RRULE` | 400 | RRULE 不合法，`message` 写明原因（如「间隔不能小于 1 分钟」「5 年内不会发生」） |
| `REMINDER_NOT_ACTIVE` | 409 | 对已完成 / 已取消的提醒推迟或改时间；单次提醒还没到点就推迟 |
| `PUSH_SUBSCRIPTION_NOT_FOUND` | 404 | 订阅不存在 |
| `PUSH_NOT_CONFIGURED` | 503 | 没配 `CICADA_VAPID_SUBJECT` 和 `CICADA_PUBLIC_ORIGIN`，无法发送推送 |
| `INVALID_ARGUMENT` | 400 | 时间没带时区、时区名无效、`endpoint` 不是 https 或指向内网、标题超长等 |

---

## 7. 通知按钮：从 Service Worker 完成 / 推迟

```mermaid
sequenceDiagram
    participant SW as Service Worker
    participant API as API（Cookie 鉴权）
    participant Page as 提醒页
    SW->>SW: notificationclick（action = complete / snooze-10m）
    SW->>API: POST /api/v1/reminders/45/complete {fireId: "901"}
    alt 2xx
        API-->>SW: OK
        SW->>SW: 关闭通知
    else 401 / 网络错误 / 其它失败
        SW->>Page: clients.openWindow("/reminders/45?pendingAction=complete&fireId=901")
        Page->>API: 登录后由页面补做同一个请求
    end
```

- `action === "complete"` → `POST /api/v1/reminders/{reminderId}/complete`，body `{fireId}`。
- `action === "snooze-10m"` → `POST /api/v1/reminders/{reminderId}/snooze`，body `{option: "10m", fireId}`。
- 没有 action（点击通知本身）→ 聚焦已打开的应用窗口并导航到 `url`，没有窗口就 `openWindow(url)`。
- **鉴权**：Service Worker 与页面同源，`fetch` 默认带同源 Cookie（`credentials: 'same-origin'`）；请求头带上防 CSRF 头。处理放在 `event.waitUntil(...)` 里，保证请求完成前 Service Worker 不被回收。
- **失败兜底**：任何非 2xx 或网络错误都打开提醒详情页并带上 `pendingAction`、`fireId`，页面加载后（必要时先登录）补做同一个请求。因为完成和推迟按 `fireId` 幂等（§4.4、§4.5），重复执行不会推迟两次。
- 每条 push 都必须调用 `showNotification`（浏览器要求推送对用户可见，不显示通知的推送可能导致权限被收回）。

---

## 8. iOS 上的推送限制

前端怎么引导归前端文档，这里列出会影响后端和产品行为的事实：

- iOS / iPadOS 16.4 起才支持网页推送，而且只对「添加到主屏幕」的网页应用生效；在 Safari 标签页里打开时订阅不了。
- 请求通知权限必须由用户点击触发，不能页面一打开就弹。
- iOS 不显示通知上的动作按钮，`actions` 会被忽略，用户只能点开通知进入提醒页操作。所以提醒详情页要把「完成」「推迟」按钮放在最显眼的位置。
- 把应用从主屏幕删除，订阅随之失效；推送服务会对这个 endpoint 返回 404 / 410，按 §5.4 自动清理。
- 设置页要显示每台设备最近一次推送成功的时间（`lastOkAt`）。某台设备 7 天没有成功送达、或 `unhealthy` 为真时，提示你在那台设备上重新打开推送。

---

## 9. 事件日志

| 事件 | 写入时机 | `data` |
|---|---|---|
| `reminders.reminder.created` | 新建 | `{source, recurring, nextFireAt, sourceRecordId?}` |
| `reminders.reminder.updated` | 修改 | `{fields}` |
| `reminders.reminder.fired` | 到点并准备推送 | `{fireId, kind, occurrenceAt, lateSeconds, skipped}` |
| `reminders.reminder.missed` | 到点时已迟到超过 24 小时 | `{fireId, occurrenceAt, skipped}` |
| `reminders.reminder.snoozed` | 推迟 | `{fireId, option, until}` |
| `reminders.reminder.completed` | 完成 | `{fireId, secondsAfterFire}` |
| `reminders.reminder.cancelled` | 取消 | `{reason, source}` |
| `notifications.push.sent` / `.failed` | 每次 SendNotification 结束 | `{kind, tag, delivered, failed, removed, reason?}` |
| `notifications.subscription.created` / `.removed` | 订阅变化 | `{subscriptionId, deviceLabel, reason?}` |

`subject_type` 分别是 `reminder` 和 `push_subscription`。

---

## 10. 配置项

| 配置 | 默认 | 说明 |
|---|---|---|
| `CICADA_PUBLIC_ORIGIN` | — | 例如 `https://cicada.example.com`；VAPID subject 的兜底值 |
| `CICADA_VAPID_SUBJECT` | — | `mailto:you@example.com` 或 https 地址 |
| `CICADA_REMINDER_MORNING_HOUR` | `9` | 「明天早上」推迟到几点 |
| `CICADA_REMINDER_EVENING_HOUR` | `20` | 「今晚」推迟到几点 |
| `CICADA_PUSH_TIMEOUT_SECONDS` | `10` | 单次推送请求超时 |
| `CICADA_PUSH_MAX_SUBSCRIPTIONS` | `20` | 订阅数上限 |

`MISSED_AFTER`（24 小时）、`LATE_NOTE_AFTER`（2 分钟）、批大小 50、重试次数 2 是代码常量，不做成配置。

---

## 11. 异常与边界情况

| 情况 | 处理 |
|---|---|
| **服务停机很久** | 重启后第一轮 `FireDueReminders`：单次提醒迟到 ≤ 24 小时照常推送并注明迟到；> 24 小时标 `missed`；重复提醒每个最多推送一条、其余计入 `skipped`，然后推进到未来的下一次；有错过时发一条汇总通知 |
| **推送前进程崩溃** | 触发记录停在 `pending`，下次启动时补投（§4.8），超过 24 小时的不再补投 |
| **同一提醒被处理两次** | `FOR UPDATE SKIP LOCKED` 认领 + 同事务推进状态；`reminder_fires_scheduled_uniq` 唯一索引兜底；设备上 `tag` 相同的通知互相替换 |
| **通知按钮点了两次 / SW 失败后页面补做** | 完成、推迟按 `fireId` 幂等 |
| **所有订阅都失效** | 提醒照样进入 `fired`，`delivery_status='failed'`，`notifications.push.failed` 事件；设置页提示「没有可用的推送设备」。Phase 1 再考虑备用渠道（总方案 §13） |
| **用户修改了 `user.timezone`** | 已有提醒保留各自创建时的 `timezone`，不自动迁移（见待定问题 1）；之后新建的提醒用新时区 |
| **夏令时切换** | 重复提醒按墙上时间展开（§2.6）；单次提醒存的是绝对时间，不受影响 |
| **RRULE 永远不会发生 / 太密** | 创建和修改时由 `validate` 拒绝 |
| **分钟级规则停机多天** | `window` 计数上限 10 000 次，不会卡住唤醒循环 |
| **推迟中的重复提醒，新一次先到** | 旧一次的推迟作废，以新一次为准（§2.4） |
| **模型给出的时间略早于现在** | 60 秒以内视为现在，立即推送；更早的报 `REMINDER_IN_PAST`，由 agent 告诉你并请你确认 |
| **推送载荷过大** | 截断 `body`，保证 JSON 不超过 3 KB |
| **VAPID 私钥泄露或需要换** | `cicada rotate-vapid`，所有设备需重新订阅 |
| **数据库触发器通知丢失** | 由平台层的唤醒循环在重连后全量重算兜底，本领域不处理 |

---

## 12. 测试要点

**领域与用例（单元测试，内存仓储 + 固定时钟）**：

- `Clock` 用假实现固定时间；`RecurrenceCalculator` 用真实的 dateutil 实现（它是纯计算），其余端口用内存版。
- 状态流转：§2.3 表格的每一格各一个用例，包括不允许的操作抛 `ReminderNotActiveError`。
- 单次提醒创建：早于现在 61 秒 → 报错；早于现在 30 秒 → 创建成功且 `next_fire_at` 已到点。
- 到点：迟到 1 分钟（正文无迟到说明）、迟到 3 小时（有「迟到 3 小时 0 分钟」）、迟到 25 小时（`missed`，不推送）。
- 重复提醒停机：每小时一次的规则停机 3 天 → 一次 `fire` 只产生一条记录，`skipped` 正确，`due_at` 在未来。
- 推迟：单次提醒推迟后再到点 → `kind='snoozed'`；重复提醒推迟期间新一次先到 → 推迟作废；同一 `fireId` 推迟两次 → 只推迟一次。
- 完成：重复提醒完成某一次不改变状态；已完成的再完成返回成功。

**重复规则与夏令时**：

- `Asia/Shanghai` 每天 09:00 → 每次都是 `01:00Z`。
- `America/New_York` 每天 09:00 跨 2026-03-08（夏令时开始）：3 月 7 日为 `14:00Z`，3 月 8 日为 `13:00Z`；跨 2026-11-01（夏令时结束）：10 月 31 日为 `13:00Z`，11 月 1 日为 `14:00Z`。
- `America/New_York` 每天 02:30 在 2026-03-08（不存在的时刻）→ 按 §2.6 的规则顺延，测试固定住实际结果，防止以后行为悄悄变化。
- `Europe/Berlin` 每天 02:30 在 2026-10-25（重复的时刻）→ 只触发一次，取第一次。
- `FREQ=MONTHLY;BYMONTHDAY=31` 跳过小月；`FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30` → `REMINDER_INVALID_RRULE`；`FREQ=SECONDLY` → 拒绝；`FREQ=MINUTELY;BYSECOND=0,30` → 间隔 30 秒，拒绝。

**集成测试（真实 PostgreSQL）**：

- 两个协程同时执行 `FireDueReminders` → 每个到点提醒只产生一条 `scheduled` 触发记录。
- 插入、修改 `next_fire_at`、改状态、删除提醒 → `LISTEN cicada_wakeup` 收到通知；只改标题 → 收不到。
- 违反 `reminders_next_fire_iff_active` 的写入被数据库拒绝（防止领域对象之外的代码绕过规则）。
- 模拟崩溃：第一段提交后不执行投递，下一轮 `FireDueReminders` 把 2 分钟前的 pending 记录补投出去。

**推送**：

- 用假的 `PushSender` 覆盖：410 → 订阅被删除且有 `removed` 事件；429 带 `Retry-After: 2` → 等 2 秒重试后成功；连续 5 次失败 → `unhealthy`；没有订阅 → 返回 `(0, 0, 0)` 且不抛错。
- 载荷：生成的 JSON 字段与共用约定第 7 节一致，且不超过 3 KB。
- VAPID：并发两次 `get_or_create` 只生成一对密钥。
- `endpoint` 为 `http://`、`https://127.0.0.1/...`、`https://10.0.0.5/...` → `INVALID_ARGUMENT`。

**手工验收**（真机）：Android Chrome 上点通知的「完成」和「10 分钟后」按钮生效；iOS 主屏幕应用能收到推送，点开后在详情页完成；关掉网络点按钮 → 打开详情页并补做。

---

## 13. 待定问题

> 2026-12-07 交叉核对后：本节中涉及跨文档约定的条目，已在[详细设计索引与共用约定第 10 节](2026-12-07-detailed-design-index.md#10-汇总后已统一的决定)统一；用户已确认的决定见该文第 11 节。两处都没有提到的条目，按本节写的默认做法执行。

1. **改了用户时区后，已有的重复提醒怎么办？** 本文默认保留各自创建时的时区（出差时「每天 9 点」仍按家里的 9 点响）。另一种做法是设置页提供「把所有重复提醒改到新时区」的批量操作。需要你决定是否在 Phase 0 做。
2. **`missed` 状态和错过汇总通知**：总方案 §4.5 只说「标记为错过、在提醒页列出」，本文新增了 `missed` 状态，并在停机后补发一条汇总通知。如果不想要汇总通知可以去掉，不影响其它部分。
3. **`data.fireId`**：本文在共用约定第 7 节的载荷 `data` 中增加了 `fireId`，用来让通知按钮精确作用于某一次触发并保证幂等。建议把它补进共用约定。
4. **`GET /push-subscriptions`**：总方案 §4.2 的接口表里没有，设置页需要它。建议补进总方案接口表。
5. **已推送但一直没处理的单次提醒要不要再提醒一次？** 目前不会（停在 `fired`，在提醒页「待处理」里）。如果需要「30 分钟后没处理就再响一次」，可以在 Phase 2 结合你对提醒的反应数据再加。
6. **跨领域 ID 不建外键**：`source_record_id`、`source_message_id` 没有外键约束，记录被删除后提醒仍保留来源 ID，详情页显示「来源记录已删除」。如果希望删除记录时同步取消由它识别出的提醒，需要在 records 的删除用例里经端口调用 `CancelReminder`，属于记录与检索文档的范围。
