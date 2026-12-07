# 模型层详细设计

- 作者：Claude Code（根据需求讨论起草）
- 创建日期：2026-12-07
- 最后更新：2026-12-07
- 状态：评审中

对应总方案 [§5 模型层](2026-12-07-cicada-design.md#5-模型层)、§4.4 的「思考模式」、§12 成本估算；共用约定见 [详细设计索引](2026-12-07-detailed-design-index.md)。

---

## 1. 范围

**包含**（代码在 `backend/src/cicada/platform/llm/`）：

- `config/models.yaml` 的完整格式和校验：provider、角色、模型能力、价格表（含 DeepSeek 高峰 / 非高峰时段）。
- 模型无关的中性类型：消息、工具、流式事件、调用结果、用量。
- 三类接口：对话（流式、非流式、结构化输出）、嵌入、语音转写；以及按角色取模型的 `ModelRouter`。
- 两个适配器：`openai-completions`（DeepSeek、硅基流动、自部署 vLLM / SGLang）和 `volcengine-asr`。
- 用量与计费：`llm_calls` 表、每次调用的记录、费用计算、月度汇总接口。
- 启动检查和测试方法。

**不包含**：

| 内容 | 在哪里 |
|---|---|
| 录入加工、图片识别的提示词；音频用 ffmpeg 转码 | [记录与检索](2026-12-07-records-detailed-design.md) |
| agent 循环、会话日志的存储、系统提示词、工具定义 | [问答 agent](2026-12-07-assistant-agent-detailed-design.md) |
| 「我」页面怎么展示用量 | [前端 PWA](2026-12-07-frontend-pwa-detailed-design.md) |
| 环境变量注入、密钥管理 | [部署与运维](2026-12-07-deployment-detailed-design.md) |

---

## 2. 模块结构与依赖

```
platform/llm/
  __init__.py            # 对外只导出 ModelRouter、中性类型、异常
  config.py              # models.yaml 的 Pydantic 模型、加载、环境变量展开、静态校验
  types.py               # 中性类型（dataclass）
  errors.py              # 异常层次
  router.py              # ModelRouter 和绑定角色的 ChatModel / EmbeddingModel / TranscriptionModel
  pricing.py             # 高峰判定、费用计算
  usage.py               # UsageRecorder：写 llm_calls；月度汇总查询
  startup.py             # 启动检查（静态 + 远程），结果存在 ModelHealth
  api.py                 # GET /api/v1/usage-stats 路由（见 §9.4、待定问题 1）
  openai_completions/
    client.py            # 每个 provider 一个 AsyncOpenAI 实例
    mapping.py           # 中性消息 → OpenAI 协议的 dict
    stream.py            # StreamAssembler：把增量拼成完整消息
    chat.py              # OpenAICompletionsChat：stream / complete / structured
    embedding.py         # OpenAICompatEmbedding
  volcengine_asr.py      # VolcengineFlashASR
```

**谁用它**：platform/llm 不包含业务概念。各领域在自己的 `app/ports.py` 里定义需要的端口（如 records 的 `Enricher`、`ImageReader`、`Embedder`、`Transcriber`，assistant 的 `ChatModel`），在 `adapters/llm/` 里基于 `ModelRouter` 实现。领域的 domain 和 app 不能 import `platform/llm`（import-linter 已禁止 `cicada.platform`）。

```
records/adapters/llm/enricher.py ──► ModelRouter.chat("fast").structured(...)
records/adapters/llm/image_reader.py ──► ModelRouter.chat("vision").structured(...)
records/adapters/search/embedder.py ──► ModelRouter.embedding().embed_documents(...)
records/adapters/asr/transcriber.py ──► ModelRouter.asr().transcribe(...)
assistant/adapters/llm/chat_model.py ──► ModelRouter.chat("agent").stream(...)
```

`ModelRouter` 在组合根（`main.py` 的 `create_app()`、`worker.py` 的 `create_worker()`）里创建一次，注入给上述适配器；进程退出时调用 `aclose()` 关闭 HTTP 连接。

---

## 3. 配置：models.yaml

### 3.1 完整示例

路径由环境变量 `CICADA_MODELS_CONFIG` 指定，默认 `backend/config/models.yaml`。`${VAR}` 会替换成环境变量的值。改配置后需要重启进程，不做热加载。

```yaml
providers:
  deepseek:
    api: openai-completions
    base_url: https://api.deepseek.com
    api_key: ${DEEPSEEK_API_KEY}
    thinking_style: deepseek        # 用 extra_body.thinking + reasoning_effort 控制思考
    reasoning_passback: true        # 历史助手消息的 reasoning_content 原样回传
    timeout_s: 120                  # 两次读之间的最长等待（流式时就是增量之间的间隔）
    max_concurrency: 8
    models:
      deepseek-flash:
        capabilities: { chat: true, tools: true, vision: true, thinking: true, json_mode: true }
        context_tokens: 1000000
        max_output_tokens: 384000
        pricing: deepseek-flash
      deepseek-v4-pro:              # 备选，角色默认不用
        capabilities: { chat: true, tools: true, thinking: true, json_mode: true }
        context_tokens: 1000000
        max_output_tokens: 384000
        pricing: deepseek-v4-pro

  siliconflow:
    api: openai-completions
    base_url: https://api.siliconflow.cn/v1
    api_key: ${SILICONFLOW_API_KEY}
    max_concurrency: 4
    models:
      Qwen/Qwen3-Embedding-8B:
        capabilities: { embedding: true }
        embedding:
          allowed_dimensions: [64, 128, 256, 512, 768, 1024, 1536, 2048, 2560, 4096]
          max_input_tokens: 32768
          batch_size: 16
        pricing: qwen3-embedding-8b

  volcengine-asr:
    api: volcengine-asr
    base_url: https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash
    resource_id: volc.bigasr.auc_turbo
    api_key: ${VOLC_ASR_API_KEY}              # 新版控制台
    # app_key: ${VOLC_ASR_APP_ID}             # 旧版控制台：APP ID + Access Token，二者与 api_key 互斥
    # access_key: ${VOLC_ASR_ACCESS_TOKEN}
    timeout_s: 300
    max_concurrency: 2
    models:
      bigmodel:
        capabilities: { asr: true }
        asr: { formats: [ogg_opus, wav, mp3], max_seconds: 7200, max_bytes: 104857600 }
        pricing: volc-asr-flash

roles:
  agent:     { provider: deepseek, model: deepseek-flash, thinking: true,  effort: high, max_output_tokens: 8192 }
  fast:      { provider: deepseek, model: deepseek-flash, thinking: false, max_output_tokens: 4096 }
  vision:    { provider: deepseek, model: deepseek-flash, thinking: false, max_output_tokens: 4096 }
  reflect:   { provider: deepseek, model: deepseek-flash, thinking: true,  effort: max,  max_output_tokens: 16384, timeout_s: 300 }
  embedding: { provider: siliconflow, model: Qwen/Qwen3-Embedding-8B, dimensions: 1024,
               query_instruction: "Given a question, retrieve the user's notes that answer it" }
  asr:       { provider: volcengine-asr, model: bigmodel, enable_itn: true, enable_punc: true }

pricing:
  currency: CNY
  timezone: Asia/Shanghai           # 高峰判定固定按北京时间，与 user.timezone 无关
  holidays: []                      # 法定节假日不算高峰，日期需要手工维护，格式 2027-01-01
  peak_schedules:
    deepseek:
      - { days: [mon, tue, wed, thu, fri], start: "09:00", end: "12:00" }
      - { days: [mon, tue, wed, thu, fri], start: "14:00", end: "18:00" }
  tables:                            # 单价：元；token 类按每百万 token
    deepseek-flash:
      unit: per_million_tokens
      schedule: deepseek
      off_peak: { input_cache_hit: 0.02, input_cache_miss: 1,   output: 4 }
      peak:     { input_cache_hit: 0.04, input_cache_miss: 2,   output: 8 }
    deepseek-v4-pro:
      unit: per_million_tokens
      schedule: deepseek
      off_peak: { input_cache_hit: 0.15, input_cache_miss: 4.5, output: 13.5 }
      peak:     { input_cache_hit: 0.30, input_cache_miss: 9,   output: 27 }
    qwen3-embedding-8b:
      unit: per_million_tokens
      flat: { input: 0.29 }          # 约 0.04 美元，以硅基流动价目页为准
    volc-asr-flash:
      unit: per_audio_hour
      flat: { audio_hour: 4.5 }      # 按量价，以火山引擎控制台为准
```

价格取自 2026-12-07 查到的官方价目；服务商调价时只改这里，历史记录的费用不重算（每次调用当时就算好存进 `llm_calls`）。

### 3.2 Schema

```python
# platform/llm/config.py
from datetime import date, time
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, HttpUrl, SecretStr, model_validator

ApiName = Literal["openai-completions", "volcengine-asr"]
ThinkingStyle = Literal["deepseek", "none"]
Effort = Literal["low", "high", "max"]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class Capabilities(BaseModel):
    chat: bool = False
    tools: bool = False
    vision: bool = False
    thinking: bool = False
    json_mode: bool = False       # response_format = json_object
    json_schema: bool = False     # response_format = json_schema（DeepSeek 目前不支持）
    strict_tools: bool = False    # 工具的 strict 模式（DeepSeek 需走 beta 地址，默认不开）
    embedding: bool = False
    asr: bool = False


class EmbeddingSpec(BaseModel):
    allowed_dimensions: list[int] | None = None   # None：不支持 dimensions 参数，返回维度固定
    max_input_tokens: int = 8192
    batch_size: int = 16


class AsrSpec(BaseModel):
    formats: list[Literal["ogg_opus", "wav", "mp3"]]
    max_seconds: int
    max_bytes: int


class ModelSpec(BaseModel):
    capabilities: Capabilities
    context_tokens: int | None = None
    max_output_tokens: int | None = None
    pricing: str | None = None                    # pricing.tables 的键；不填则费用记 0 并告警
    embedding: EmbeddingSpec | None = None
    asr: AsrSpec | None = None


class ProviderConfig(BaseModel):
    api: ApiName
    base_url: HttpUrl
    api_key: SecretStr | None = None
    app_key: SecretStr | None = None              # 仅 volcengine-asr 旧版控制台
    access_key: SecretStr | None = None
    resource_id: str | None = None                # 仅 volcengine-asr
    thinking_style: ThinkingStyle = "none"
    reasoning_passback: bool = False
    max_tokens_field: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    timeout_s: float = 120
    connect_timeout_s: float = 10
    max_concurrency: int = 8
    max_retries: int = 2
    proxy: str | None = None
    models: dict[str, ModelSpec]


class ChatRoleConfig(BaseModel):
    provider: str
    model: str
    thinking: bool = False
    effort: Effort | None = None                  # 只在 thinking=true 时有意义
    max_output_tokens: int = 4096
    timeout_s: float | None = None                # 覆盖 provider 的 timeout_s


class EmbeddingRoleConfig(BaseModel):
    provider: str
    model: str
    dimensions: int = 1024                        # 必须等于 chunks.embedding 的列维度
    query_instruction: str


class AsrRoleConfig(BaseModel):
    provider: str
    model: str = "bigmodel"
    enable_itn: bool = True
    enable_punc: bool = True


class Roles(BaseModel):
    agent: ChatRoleConfig
    fast: ChatRoleConfig
    vision: ChatRoleConfig
    reflect: ChatRoleConfig
    embedding: EmbeddingRoleConfig
    asr: AsrRoleConfig


class PriceSet(BaseModel):
    input_cache_hit: Decimal | None = None
    input_cache_miss: Decimal | None = None
    output: Decimal | None = None
    input: Decimal | None = None                  # 嵌入
    audio_hour: Decimal | None = None             # 语音


class PeakWindow(BaseModel):
    days: list[Weekday]
    start: time
    end: time                                     # 左闭右开


class PricingTable(BaseModel):
    unit: Literal["per_million_tokens", "per_audio_hour"]
    schedule: str | None = None                   # peak_schedules 的键；None 表示不分时段
    off_peak: PriceSet | None = None
    peak: PriceSet | None = None
    flat: PriceSet | None = None


class Pricing(BaseModel):
    currency: Literal["CNY"] = "CNY"
    timezone: str = "Asia/Shanghai"
    holidays: list[date] = []
    peak_schedules: dict[str, list[PeakWindow]] = {}
    tables: dict[str, PricingTable] = {}


class ModelsConfig(BaseModel):
    providers: dict[str, ProviderConfig]
    roles: Roles
    pricing: Pricing

    @model_validator(mode="after")
    def _check_references(self) -> "ModelsConfig":
        ...  # 见 3.3，所有静态校验都在这里，失败抛 ValueError
```

### 3.3 加载与静态校验

加载顺序：读 YAML → 展开 `${VAR}` → Pydantic 校验 → 引用和能力校验。任何一步失败，进程启动失败并打印哪一项不对。

| 检查 | 失败时 |
|---|---|
| 角色引用的 provider 存在，且 `model` 在该 provider 的 `models` 里声明过 | 启动失败 |
| 被角色引用的 provider 所用的环境变量都有值；没被引用的 provider 缺密钥只告警 | 启动失败 / 告警 |
| `agent` 的模型 `capabilities.tools = true`；`vision` 的模型 `vision = true`；`fast`、`vision` 的模型 `json_mode = true` | 启动失败 |
| `thinking: true` 的角色，模型 `thinking = true`，且 provider 的 `thinking_style` 不是 `none` | 启动失败 |
| `effort` 只出现在 `thinking: true` 的角色上 | 启动失败 |
| `embedding` 角色的模型有 `embedding` 能力；`dimensions` 在 `allowed_dimensions` 里，或 `allowed_dimensions` 为空（不支持指定维度，留给远程检查核对） | 启动失败 |
| `embedding.dimensions == 1024`（`chunks.embedding` 是 `vector(1024)`） | 启动失败，提示改表结构需要迁移 |
| `asr` 角色的 provider 的 `api = volcengine-asr`；`api_key` 与 `app_key + access_key` 二选一 | 启动失败 |
| 模型声明了 `pricing` 时，`pricing.tables` 里有这个键；表的 `schedule` 在 `peak_schedules` 里 | 启动失败 |
| 模型没有声明 `pricing` | 告警，该模型的费用记 0 |
| `pricing.timezone` 是合法的 IANA 时区 | 启动失败 |

---

## 4. 中性类型

```python
# platform/llm/types.py
from dataclasses import dataclass, field
from typing import Any, Literal

ChatRoleName = Literal["agent", "fast", "vision", "reflect"]


@dataclass(frozen=True)
class TextPart:
    text: str


@dataclass(frozen=True)
class ImagePart:
    data: bytes
    mime: Literal["image/jpeg", "image/png", "image/gif", "image/webp"]
    detail: Literal["auto", "low", "high"] | None = None   # None：不发送，用服务端默认


ContentPart = TextPart | ImagePart


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str              # 模型给出的 JSON 字符串，原样保存、原样回传；解析和校验由调用方做


@dataclass(frozen=True)
class SystemMessage:
    content: str


@dataclass(frozen=True)
class UserMessage:
    content: str | tuple[ContentPart, ...]


@dataclass(frozen=True)
class AssistantMessage:
    content: str | None
    reasoning_content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()


@dataclass(frozen=True)
class ToolMessage:
    tool_call_id: str
    content: str


Message = SystemMessage | UserMessage | AssistantMessage | ToolMessage


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema；由调用方保证每次生成的内容和键顺序一致（缓存）


@dataclass(frozen=True)
class ChatRequest:
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...] = ()
    tool_choice: Literal["auto", "none"] = "auto"
    response_format: Literal["text", "json_object"] = "text"
    max_output_tokens: int | None = None        # None：用角色配置


@dataclass(frozen=True)
class Usage:
    input_tokens: int | None = None
    cache_hit_tokens: int | None = None
    output_tokens: int | None = None            # 含思考 token（OpenAI 协议的 completion_tokens）
    reasoning_tokens: int | None = None         # 服务商返回才有，只用于分析，不重复计费


FinishReason = Literal["stop", "tool_calls", "length", "content_filter", "other"]


@dataclass(frozen=True)
class ChatResult:
    message: AssistantMessage
    finish_reason: FinishReason
    usage: Usage
    provider: str
    model: str
    latency_ms: int
    provider_request_id: str | None = None


# ---- 流式事件 ----
@dataclass(frozen=True)
class ReasoningDelta:
    text: str


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCallStarted:
    index: int
    call_id: str
    name: str                   # 名字一出现就发，前端可以提前显示「正在检索…」


@dataclass(frozen=True)
class ToolCallReady:
    call: ToolCall              # 参数已完整


@dataclass(frozen=True)
class Completed:
    result: ChatResult          # 最后一个事件


ChatEvent = ReasoningDelta | TextDelta | ToolCallStarted | ToolCallReady | Completed


# ---- 调用上下文：只用于记账，不发给模型 ----
@dataclass(frozen=True)
class CallContext:
    purpose: str                # <领域>.<用途>，如 assistant.step、records.enrich、records.image、records.embed、records.transcribe
    conversation_id: int | None = None
    turn_id: int | None = None
    step: int | None = None
    subject_type: str | None = None   # record、reminder……
    subject_id: str | None = None


# ---- 嵌入与转写 ----
@dataclass(frozen=True)
class Utterance:
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True)
class Transcript:
    text: str                   # 静音时为空字符串
    duration_ms: int
    utterances: tuple[Utterance, ...] = ()
    provider_log_id: str | None = None
```

`ChatResult.message` 就是要写进会话日志的那条助手消息：`content`、`reasoning_content`、`tool_calls` 都原样保留。

---

## 5. 对外接口：ModelRouter

业务适配器只接触 `ModelRouter` 返回的「绑定了角色的模型」，拿不到 provider 和模型名，也不能临时换模型。

```python
# platform/llm/router.py
class ChatModel:
    """绑定一个对话角色。线程不安全无所谓：只在事件循环里用。"""

    @property
    def info(self) -> ModelInfo: ...          # provider、model、capabilities，供写入 conversations.provider/model

    def stream(self, req: ChatRequest, ctx: CallContext) -> AsyncIterator[ChatEvent]: ...
    async def complete(self, req: ChatRequest, ctx: CallContext) -> ChatResult: ...
    async def structured(self, req: ChatRequest, schema: type[M], ctx: CallContext) -> M: ...
    # M 是 pydantic.BaseModel 的子类，由调用方的适配器定义，转换成领域 dataclass 也在适配器里做


class EmbeddingModel:
    @property
    def info(self) -> ModelInfo: ...          # 含 dimensions，records 写 chunks.embed_model 时用 "<provider>/<model>@<dim>"

    async def embed_documents(self, texts: Sequence[str], ctx: CallContext) -> list[list[float]]: ...
    async def embed_query(self, text: str, ctx: CallContext) -> list[float]: ...


class TranscriptionModel:
    async def transcribe(self, audio: bytes, fmt: Literal["ogg_opus", "wav", "mp3"], ctx: CallContext) -> Transcript: ...


class ModelRouter:
    def __init__(self, config: ModelsConfig, recorder: UsageRecorder, health: ModelHealth) -> None: ...
    def chat(self, role: ChatRoleName) -> ChatModel: ...
    def embedding(self) -> EmbeddingModel: ...
    def asr(self) -> TranscriptionModel: ...
    async def aclose(self) -> None: ...
```

和总方案 §5.3 相比有两处细化：每个方法多一个 `ctx: CallContext`（记账用）；转写返回 `Transcript`（带分句和时长），不再只返回字符串。

每个绑定模型内部都是同一个包装顺序：

```
能力检查 → 获取 provider 的并发信号量 → 调用适配器（含重试）→ 记录 llm_calls → 返回 / 抛异常
```

---

## 6. openai-completions 适配器

### 6.1 客户端与请求参数

每个 provider 一个 `AsyncOpenAI` 实例，共用一个 `httpx.AsyncClient`：

```python
client = AsyncOpenAI(
    base_url=str(p.base_url),
    api_key=p.api_key.get_secret_value() if p.api_key else "EMPTY",   # 自部署可以没有密钥
    max_retries=0,                       # 重试由我们自己控制，避免和 SDK 的重试叠加
    http_client=httpx.AsyncClient(
        proxy=p.proxy,
        timeout=httpx.Timeout(connect=p.connect_timeout_s, read=p.timeout_s, write=30, pool=10),
    ),
)
```

请求参数的组装：

```python
def build_params(req: ChatRequest, role: ChatRoleConfig, p: ProviderConfig, *, stream: bool) -> dict[str, Any]:
    params: dict[str, Any] = {
        "model": role.model,
        "messages": [to_openai(m, p) for m in req.messages],
        p.max_tokens_field: req.max_output_tokens or role.max_output_tokens,
    }
    if stream:
        params["stream"] = True
        params["stream_options"] = {"include_usage": True}   # 待定问题 5
    if req.tools:
        params["tools"] = [tool_to_openai(t, strict=caps.strict_tools) for t in req.tools]
        params["tool_choice"] = req.tool_choice
    if req.response_format == "json_object":
        params["response_format"] = {"type": "json_object"}
    if p.thinking_style == "deepseek":
        params["extra_body"] = {"thinking": {"type": "enabled" if role.thinking else "disabled"}}
        if role.thinking and role.effort:
            params["reasoning_effort"] = role.effort          # low / high / max
    return params
```

- 不发送 `temperature`、`top_p` 等采样参数：DeepSeek 思考模式下它们不生效，非思考模式用服务端默认即可。以后确实需要时再加到角色配置里。
- `tool_choice` 只支持 `auto` 和 `none`。DeepSeek 文档只说明了 `none` 的行为（带了工具也不调用）；不使用强制调用某个工具的写法，需要模型调用工具时靠提示词引导。
- 严格模式（`strict: true`）只在模型声明 `strict_tools` 时添加。DeepSeek 的严格模式要把 `base_url` 换成 `https://api.deepseek.com/beta`，并要求每个对象的所有属性都在 `required` 里、`additionalProperties: false`，不支持字符串的 `minLength` / `maxLength` 和数组的 `minItems` / `maxItems`。开启时，`tool_to_openai` 先检查 schema 是否满足这些要求，不满足直接抛 `CapabilityError`，不发请求。
- 不使用 DeepSeek 的 Files API：图片一律用 base64 内联，省掉文件的生命周期管理。

### 6.2 消息映射

| 中性类型 | OpenAI 协议 |
|---|---|
| `SystemMessage` | `{"role": "system", "content": text}` |
| `UserMessage`（纯文本） | `{"role": "user", "content": text}` |
| `UserMessage`（含图片） | `{"role": "user", "content": [{"type": "text", "text": ...}, {"type": "image_url", "image_url": {"url": "data:<mime>;base64,<...>", "detail"?: ...}}]}` |
| `AssistantMessage` | `{"role": "assistant", "content": content or "", "tool_calls"?: [{"id", "type": "function", "function": {"name", "arguments"}}], "reasoning_content"?: ...}` |
| `ToolMessage` | `{"role": "tool", "tool_call_id": id, "content": text}` |

规则：

- **`reasoning_content` 回传**：provider 的 `reasoning_passback = true` 时，历史里每一条带 `reasoning_content` 的助手消息都原样带上。DeepSeek 的规则是：请求里带工具时，之后每次请求都必须带回所有历史助手消息的 `reasoning_content`（包括没调用工具的那几轮），否则返回 400；不带工具时它会忽略这个字段。所以「有就带」最简单，也不会出错。自部署的 vLLM / SGLang 默认 `reasoning_passback: false`，以免服务端不认识这个字段。
- 消息用普通 dict 组装。`reasoning_content` 不在 SDK 的类型定义里，但 SDK 会把 dict 原样序列化发出；契约测试（§12.3）专门验证这一点。
- 图片只允许出现在 `UserMessage` 里。DeepSeek 不允许助手消息带图片（返回 400），映射时遇到直接抛 `CapabilityError`。
- 图片发给 `vision = false` 的模型，抛 `CapabilityError`，不发请求。
- 单张图片 base64 前超过 20 MB 时抛 `CapabilityError`（DeepSeek 内联图片上限 32 MiB、整个请求 48 MiB，前端已把图片压到长边 2048 px，正常不会触发）。

### 6.3 流式拼装

DeepSeek 流式返回的每个 chunk 里，`choices[0].delta` 可能包含：`reasoning_content`（思考，先于正文出现）、`content`（正文）、`tool_calls`（工具调用的片段）。工具调用按 `index` 分片到达：同一个 `index` 的第一片带 `id` 和 `function.name`，之后只有 `function.arguments` 的片段，需要拼接。

```python
# platform/llm/openai_completions/stream.py
@dataclass
class _PartialCall:
    id: str = ""
    name: str = ""
    args: list[str] = field(default_factory=list)
    announced: bool = False


class StreamAssembler:
    def __init__(self) -> None:
        self._text: list[str] = []
        self._reasoning: list[str] = []
        self._calls: dict[int, _PartialCall] = {}
        self.finish_reason: str | None = None
        self.raw_usage: Any = None

    def feed(self, chunk: ChatCompletionChunk) -> list[ChatEvent]:
        events: list[ChatEvent] = []
        if chunk.usage is not None:                      # include_usage 时最后一个 chunk 带用量
            self.raw_usage = chunk.usage
        for choice in chunk.choices:                     # 只请求一个候选，循环只是为了不假设长度
            delta = choice.delta
            reasoning = (delta.model_extra or {}).get("reasoning_content")
            if reasoning:
                self._reasoning.append(reasoning)
                events.append(ReasoningDelta(reasoning))
            if delta.content:
                self._text.append(delta.content)
                events.append(TextDelta(delta.content))
            for tc in delta.tool_calls or []:
                part = self._calls.setdefault(tc.index, _PartialCall())
                if tc.id:
                    part.id = tc.id
                if tc.function and tc.function.name:
                    part.name += tc.function.name
                if tc.function and tc.function.arguments:
                    part.args.append(tc.function.arguments)
                if part.id and part.name and not part.announced:
                    part.announced = True
                    events.append(ToolCallStarted(tc.index, part.id, part.name))
            if choice.finish_reason:
                self.finish_reason = choice.finish_reason
        return events

    def finish(self) -> tuple[AssistantMessage, list[ToolCallReady]]:
        calls = tuple(
            ToolCall(id=p.id, name=p.name, arguments="".join(p.args) or "{}")
            for _, p in sorted(self._calls.items())
        )
        message = AssistantMessage(
            content="".join(self._text) or None,
            reasoning_content="".join(self._reasoning) or None,
            tool_calls=calls,
        )
        return message, [ToolCallReady(c) for c in calls]
```

`OpenAICompletionsChat.stream` 的流程：

```python
async def stream(self, req, role, ctx) -> AsyncIterator[ChatEvent]:
    started = monotonic()
    first_event_at: float | None = None
    asm = StreamAssembler()
    response = await self._create_with_retry(build_params(req, role, self._p, stream=True))  # 见 6.5
    async with response:                                  # 调用方取消时这里会关闭 HTTP 连接
        async for chunk in response:
            for ev in asm.feed(chunk):
                first_event_at = first_event_at or monotonic()
                yield ev
    message, ready = asm.finish()
    for ev in ready:
        yield ev
    yield Completed(ChatResult(
        message=message,
        finish_reason=normalize_finish_reason(asm.finish_reason),
        usage=usage_from_openai(asm.raw_usage),
        provider=self._name, model=role.model,
        latency_ms=ms_since(started),
        provider_request_id=response.response.headers.get("x-request-id"),
    ))
```

- `ToolCallReady` 在流结束后统一发出，保证参数完整；`ToolCallStarted` 在名字到达时就发。
- 极少数兼容服务不给 `index`：按 `id` 归并，`id` 也没有时按出现顺序编号。
- `finish_reason` 归一化：`stop`、`tool_calls`、`length`、`content_filter` 照搬；其它值记 `other` 并在日志里写原值。`other` 且没有任何正文和工具调用时，按 `ProviderUnavailableError` 处理（可重试）。
- 首个增量的耗时写进 `llm_calls.ttft_ms`。
- `complete()` 用非流式请求，结果组装方式相同（直接读 `choices[0].message`，`reasoning_content` 同样从 `model_extra` 取）。
- `usage_from_openai`：`input_tokens = prompt_tokens`；`cache_hit_tokens = prompt_cache_hit_tokens`（DeepSeek 的字段，见已核对的缓存文档），没有这个字段时为 `None`；`output_tokens = completion_tokens`；`reasoning_tokens` 取 `completion_tokens_details.reasoning_tokens`（如果有，见待定问题 6）。

### 6.4 结构化输出

DeepSeek 只支持 `response_format: {"type": "json_object"}`，不支持 json_schema。实现：

```mermaid
sequenceDiagram
    participant A as 领域适配器
    participant M as ChatModel.structured
    participant P as openai-completions
    A->>M: structured(req, EnrichResult, ctx)
    M->>M: 在最后一条 system 消息后追加 schema 和示例
    M->>P: complete(json_object)
    P-->>M: content
    alt 内容为空白 / 不是 JSON / 校验不过 / finish_reason=length
        M->>P: 追加「上次输出 + 错误说明」，再 complete 一次
        P-->>M: content
        alt 仍然不合格
            M-->>A: StructuredOutputError(raw, errors)
        end
    end
    M-->>A: EnrichResult 实例
```

- **追加的说明**（放在 system 消息末尾，DeepSeek 要求提示里出现「json」字样并给示例）：

  ```
  只输出一个 JSON 对象，不要输出其它文字。JSON 必须符合下面的 JSON Schema：
  <schema.model_json_schema() 的紧凑 JSON>
  示例：
  <schema 上定义的 json_example() 的输出>
  ```

  每个结构化输出模型都要提供 `json_example()` 类方法，返回一个合法样例；没有就在单元测试里失败。
- **校验**：`content.strip()` 为空、`json.loads` 失败、`schema.model_validate` 失败、`finish_reason == "length"`，都算不合格。
- **重试**：只重试一次。重试请求在原消息后追加两条：助手消息（原样的错误输出，空白时写「（空）」）和用户消息「上次的输出不合格：<错误摘要，最多 500 字>。只输出修正后的 JSON 对象。」两次调用都记 `llm_calls`。
- **失败**：抛 `StructuredOutputError`，带最后一次的原始输出和错误，`retryable = False`（换一次请求大概率还是同样的结果；记录加工任务因此失败时，由 records 决定是否标记「待加工」）。
- 以后某个模型声明了 `json_schema` 能力，就直接用 `response_format: {"type": "json_schema", ...}`，校验和重试逻辑不变。
- 结构化输出不支持流式；`structured()` 内部用 `complete()`。

### 6.5 超时、重试与并发

**超时**：`read` 超时取角色的 `timeout_s`（没有就用 provider 的）。流式时它表示「两个增量之间最长等多久」，不是整个回答的时长上限；整轮对话的时长上限由 assistant 控制。

**重试**（`_create_with_retry`，只包住「发出请求 → 拿到响应头 / 第一个 chunk」这一段）：

| 情况 | 是否重试 |
|---|---|
| 连接失败、连接超时、读超时（还没收到任何增量） | 重试 |
| HTTP 429 | 重试；有 `Retry-After` 头就按它等，最多等 30 秒，否则走退避 |
| HTTP 500、502、503、504 | 重试 |
| HTTP 400、401、403、404、422 | 不重试 |
| 流式已经产出过事件之后出错 | 不重试，直接抛（已经推给用户的文字不能重来） |

退避：第 n 次重试前等 `0.5 × 2^(n-1)` 秒，加 0–30% 随机抖动；次数上限取 provider 的 `max_retries`（默认 2）。

**并发**：每个 provider 一个 `asyncio.Semaphore(max_concurrency)`，流式调用在整个流期间都占着名额。等待名额本身不设超时：worker 的任务和 API 请求排队即可。语音 provider 默认 2 路，和总方案 §13「worker 里语音任务并发数为 2」一致（火山引擎默认 5 路并发）。

**取消**：调用方取消（例如用户关掉对话页面，SSE 断开）时，`async with response` 会关闭 HTTP 连接；这次调用按 `status = error`、`error_code = CANCELLED` 记账，用量字段留空（服务端可能仍然计费，这部分我们记不到）。

### 6.6 异常

```python
# platform/llm/errors.py
class LLMError(Exception):
    retryable: bool = False
    def __init__(self, message: str, *, provider: str, model: str | None = None,
                 status: int | None = None, provider_request_id: str | None = None) -> None: ...

class ProviderUnavailableError(LLMError): retryable = True    # 网络、超时、5xx，重试后仍失败
class RateLimitedError(LLMError):         retryable = True    # 429；带 retry_after
class ProviderAuthError(LLMError): ...                        # 401、403：密钥或权限配置问题
class ModelNotFoundError(LLMError): ...                       # 404、模型名已下线
class BadRequestError(LLMError): ...                          # 400、422：通常是我们的 bug
class ContentRefusedError(LLMError): ...                      # finish_reason = content_filter
class OutputTruncatedError(LLMError): ...                     # complete() 时 finish_reason = length
class StructuredOutputError(LLMError): ...                    # 结构化输出两次都不合格
class CapabilityError(LLMError): ...                          # 请求用了模型不支持的能力，没有发出
class TranscriptionError(LLMError): ...                       # 语音转写失败的基类
class AudioFormatError(TranscriptionError): ...               # 格式不对，不重试
class AudioInputError(TranscriptionError): ...                # 空音频、超长、超大，不重试
```

- SDK 的异常（`openai.APIConnectionError`、`APITimeoutError`、`RateLimitError`、`APIStatusError` 等）和 httpx 的异常在适配器里转换成上面的类型，`raise ... from err` 保留原因；不让 SDK 的异常漏出 platform/llm。
- 流式时 `finish_reason = length` 不抛异常，正常返回 `Completed`，由 assistant 决定怎么处理（例如提示「回答太长被截断」）。`complete()` 遇到 `length` 抛 `OutputTruncatedError`。
- 领域适配器把这些异常转换成领域异常：例如 assistant 把所有 `LLMError` 转成 `MODEL_UNAVAILABLE`；worker 根据 `retryable` 决定任务是否退避重试。

---

## 7. 嵌入

`OpenAICompatEmbedding` 调用 `client.embeddings.create(model=..., input=[...], dimensions=1024, encoding_format="float")`。

- **维度**：模型声明了 `allowed_dimensions` 时发送 `dimensions`；没有声明（例如某些自部署服务不支持这个参数）就不发，返回后检查长度，不等于角色配置的 `dimensions` 时抛 `CapabilityError`（启动检查会提前发现，见 §10）。硅基流动的 Qwen3-Embedding-8B 支持 64 到 4096 之间的十档，取 1024。
- **查询说明**：Qwen3-Embedding 区分查询和文档。`embed_query` 把查询拼成官方格式 `f"Instruct: {query_instruction}\nQuery:{text}"`；`embed_documents` 原样发送。说明文字来自角色配置的 `query_instruction`，官方建议用英文。
- **批量**：`embed_documents` 按模型的 `batch_size`（默认 16，硅基流动的单次上限以官方文档为准）分批，批与批之间串行，每批一次 HTTP 请求、一条 `llm_calls`；返回结果按响应里的 `index` 排序，保证与输入顺序一致。
- **长文本**：分块由 records 负责（约 500 字一块），正常远小于模型的 32K token 上限。适配器只做兜底：单条超过 8000 个字符时截断并打告警日志，不报错。
- **空字符串**：调用方不应传入；传入时抛 `BadRequestError`，不发请求。
- **向量**：原样返回 float 列表，不做归一化。检索用余弦距离，归一化与否不影响结果。
- 重试、并发、异常同 §6.5、§6.6。

---

## 8. volcengine-asr 适配器

对应火山引擎豆包语音「大模型录音文件识别（极速版）」。同步接口，一次请求返回结果。

**输入要求**（转码由 records 完成，这里只检查）：

| 项 | 要求 |
|---|---|
| 格式 | `ogg_opus`（推荐，16 kHz 单声道）、`wav`、`mp3` |
| 大小 | 不超过 100 MB（服务端上限）；超过 20 MB 打告警日志（官方建议 20 MB 以内） |
| 时长 | 不超过 2 小时（服务端上限）；总方案限定单条语音 20 分钟，这一层不重复限制 |

不满足就抛 `AudioInputError`，不发请求。

**请求**：

```python
headers = {
    "X-Api-Resource-Id": p.resource_id,              # volc.bigasr.auc_turbo
    "X-Api-Request-Id": str(uuid4()),
    "X-Api-Sequence": "-1",
    "Content-Type": "application/json",
}
if p.api_key:                                        # 新版控制台
    headers["X-Api-Key"] = p.api_key.get_secret_value()
else:                                                # 旧版控制台
    headers["X-Api-App-Key"] = p.app_key.get_secret_value()
    headers["X-Api-Access-Key"] = p.access_key.get_secret_value()

body = {
    "user": {"uid": "cicada"},                       # 固定值，不放任何个人信息
    "audio": {"data": base64.b64encode(audio).decode()},
    "request": {
        "model_name": "bigmodel",
        "enable_itn": role.enable_itn,
        "enable_punc": role.enable_punc,
        "show_utterances": True,                     # 见待定问题 7
    },
}
response = await http.post(str(p.base_url), json=body, headers=headers, timeout=p.timeout_s)
```

base64 会让请求体比音频大约 1/3；20 分钟的 Ogg Opus 约 5 MB，编码后约 7 MB。

**响应处理**：先看 HTTP 状态码（401 / 403 → `ProviderAuthError`，429 → `RateLimitedError`，5xx → `ProviderUnavailableError`），再看响应头 `X-Api-Status-Code`：

| `X-Api-Status-Code` | 含义 | 处理 |
|---|---|---|
| `20000000` | 成功 | 解析结果 |
| `20000003` | 静音音频 | 返回 `Transcript(text="", ...)`，不算失败 |
| `45000001` | 请求参数无效 | `BadRequestError`，不重试 |
| `45000002` | 空音频 | `AudioInputError`，不重试 |
| `45000151` | 音频格式不正确 | `AudioFormatError`，不重试 |
| `550xxxxx`（含 `55000031` 服务器繁忙） | 服务端错误 | `ProviderUnavailableError`，可重试 |
| `20000001`、`20000002` 等其它值 | 极速版不应出现 | 记录原值，按 `ProviderUnavailableError` 处理 |

每次响应（成功或失败）都把响应头 `X-Tt-Logid` 写进日志，并存到 `llm_calls.provider_request_id`，找火山引擎排查问题时要用。

**结果解析**：

```python
data = response.json()
utterances = tuple(
    Utterance(start_ms=u["start_time"], end_ms=u["end_time"], text=u["text"])
    for u in data["result"].get("utterances", [])
)
return Transcript(
    text=data["result"]["text"],
    duration_ms=int(data["audio_info"]["duration"]),   # 毫秒（官方样例：2499 对应约 2.5 秒）
    utterances=utterances,
    provider_log_id=response.headers.get("X-Tt-Logid"),
)
```

分句里的逐字 `words` 不保留，records 只需要分句文本和时间戳（存进记录的 `meta`）。

**计费**：按 `duration_ms` 换算成小时乘以单价；静音（`20000003`）也有时长时照常记账。双声道按单声道计费，我们发的本来就是单声道。

---

## 9. 用量与计费

### 9.1 `llm_calls` 表

```sql
CREATE TABLE llm_calls (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind                text NOT NULL CHECK (kind IN ('chat', 'embedding', 'asr')),
    role                text NOT NULL CHECK (role IN ('agent', 'fast', 'vision', 'reflect', 'embedding', 'asr')),
    purpose             text NOT NULL,                 -- CallContext.purpose，如 records.enrich
    provider            text NOT NULL,
    model               text NOT NULL,
    conversation_id     bigint,                        -- 不加外键：conversations 归 assistant 领域
    turn_id             bigint,
    step                smallint,
    subject_type        text,
    subject_id          text,
    status              text NOT NULL CHECK (status IN ('ok', 'error')),
    finish_reason       text,
    input_tokens        integer,
    cache_hit_tokens    integer,
    output_tokens       integer,
    reasoning_tokens    integer,
    audio_ms            integer,
    latency_ms          integer NOT NULL,
    ttft_ms             integer,                       -- 流式：首个增量的耗时
    peak                boolean NOT NULL,              -- 调用开始时是否处于高峰时段
    cost_cny            numeric(12, 6) NOT NULL DEFAULT 0,
    request_id          text,                          -- 本服务的 request id（来自 contextvars）
    provider_request_id text,                          -- 服务商返回的请求 id / X-Tt-Logid
    error_code          text,                          -- 异常类名或 CANCELLED
    error               text,                          -- 错误摘要，最多 1000 字，不含密钥和用户内容
    created_at          timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX llm_calls_created_at_idx ON llm_calls (created_at);
CREATE INDEX llm_calls_conversation_idx ON llm_calls (conversation_id, turn_id) WHERE conversation_id IS NOT NULL;
```

和总方案 §6.1 的字段相比，增加了 `kind`、`purpose`、`subject_*`、`status`、`finish_reason`、`audio_ms`、`ttft_ms`、`request_id`、`provider_request_id`、`error_code`；`error` 保留。`llm_calls` 只追加，不更新、不删除（单人使用一年几十万行，不需要清理）。

### 9.2 记录时机

- 每次真正发出的 HTTP 请求记一条（结构化输出重试算两条，嵌入每批一条）；因能力检查没发出的请求不记。
- 记录在调用结束后进行（流式是在流结束、出错或被取消时），用 platform 自己的短事务插入，不参与业务的 `UnitOfWork`。
- 记录失败只打告警日志，不影响业务调用的结果。
- `error` 字段只写异常类型和服务商返回的错误说明，不写请求内容（避免把用户记录写进日志表）。

### 9.3 费用计算与高峰判定

**高峰判定**（`pricing.py`）：取调用**开始**时刻，换算到 `pricing.timezone`（北京时间）。日期在 `holidays` 里 → 非高峰；否则按表引用的 `peak_schedules` 判断星期和时间是否落在某个窗口内（左闭右开，例如 `09:00 ≤ t < 12:00`）。表没有 `schedule` 时一律按 `flat` 计价。

**费用**（结果保留 6 位小数，`Decimal` 计算）：

| kind | 公式（单价按高峰 / 非高峰取 `peak` 或 `off_peak`，不分时段取 `flat`） |
|---|---|
| chat | `(hit × input_cache_hit + (input − hit) × input_cache_miss + output × output) / 1,000,000`，其中 `hit = cache_hit_tokens or 0`；服务商没给 `cache_hit_tokens` 时全部按未命中算（偏高估） |
| embedding | `input_tokens × input / 1,000,000` |
| asr | `audio_ms / 3,600,000 × audio_hour` |

- `output_tokens` 用 `completion_tokens`，其中已包含思考 token；`reasoning_tokens` 只记录，不再单独计费。DeepSeek 思考 token 的计费口径以官方文档为准。
- 没拿到用量（例如被取消）时费用记 0。
- 模型没有配置价格时费用记 0，启动时已告警。

### 9.4 月度汇总：`GET /api/v1/usage-stats`

查询参数 `month=YYYY-MM`（默认当月），月份边界按 `user.timezone` 计算，再换成 UTC 查询。

```sql
-- 按角色汇总
SELECT role, kind,
       count(*)                                   AS calls,
       count(*) FILTER (WHERE status = 'error')   AS errors,
       coalesce(sum(input_tokens), 0)             AS input_tokens,
       coalesce(sum(cache_hit_tokens), 0)         AS cache_hit_tokens,
       coalesce(sum(output_tokens), 0)            AS output_tokens,
       coalesce(sum(reasoning_tokens), 0)         AS reasoning_tokens,
       coalesce(sum(audio_ms), 0)                 AS audio_ms,
       sum(cost_cny)                              AS cost_cny
FROM llm_calls
WHERE created_at >= :start_utc AND created_at < :end_utc
GROUP BY role, kind
ORDER BY role;

-- 按天的花费
SELECT (created_at AT TIME ZONE :tz)::date AS day, sum(cost_cny) AS cost_cny
FROM llm_calls
WHERE created_at >= :start_utc AND created_at < :end_utc
GROUP BY day
ORDER BY day;
```

响应：

```json
{
  "code": "OK",
  "message": "成功",
  "data": {
    "month": "2026-12",
    "timezone": "Asia/Shanghai",
    "currency": "CNY",
    "totalCost": "12.345678",
    "cacheHitRate": 0.83,
    "byRole": [
      {
        "role": "agent", "kind": "chat", "calls": 320, "errors": 2,
        "inputTokens": 2100000, "cacheHitTokens": 1750000, "outputTokens": 410000,
        "reasoningTokens": 260000, "audioSeconds": 0, "cost": "3.120000"
      },
      { "role": "asr", "kind": "asr", "calls": 41, "errors": 0, "audioSeconds": 18000, "cost": "22.500000" }
    ],
    "daily": [{ "date": "2026-12-01", "cost": "0.410000" }],
    "modelStatus": [
      { "role": "agent", "provider": "deepseek", "model": "deepseek-flash", "status": "ok", "checkedAt": "2026-12-07T08:00:00Z" }
    ]
  },
  "requestId": "…"
}
```

- `cacheHitRate` = 对话类调用的 `cache_hit_tokens` 之和 / `input_tokens` 之和；没有数据时为 `null`。
- 金额按后端架构规范用 `Decimal` 字符串。
- `modelStatus` 来自启动检查（§10），让「我」页面能显示「配置的模型已下线」这类告警。

---

## 10. 启动检查

`cicada serve` 和 `cicada worker` 启动时都执行；也可以单独运行 `cicada check-models` 输出结果。

1. **静态校验**：§3.3 的全部检查。失败则进程退出。
2. **远程检查**（后台进行，不阻塞启动，结果写入内存中的 `ModelHealth`）：
   - 对每个被角色引用的 `openai-completions` provider 调用 `client.models.list()`（即 `GET {base_url}/models`），确认角色用到的模型名在列表里。不在 → 该角色状态 `model_missing`；请求失败 → `unreachable`（网络抖动不当成配置错误）；401 / 403 → `auth_failed`。DeepSeek、硅基流动的 `/models` 返回格式以官方文档为准。
   - 嵌入：用 `embed_query("ping")` 实际请求一次，检查返回维度等于 1024。不等 → `dimension_mismatch`，这时 records 的向量化会直接失败而不是写入错误维度的向量。
   - 火山引擎没有模型列表接口，不做远程检查，状态记 `unchecked`；第一次真实调用后更新为 `ok` 或对应错误。
3. **状态展示**：`ModelHealth` 的结果在日志里以告警输出，并通过 `GET /api/v1/usage-stats` 的 `modelStatus` 返回。每次真实调用成功或失败也会更新对应角色的状态，所以不需要定时重新检查（worker 不做轮询）。

---

## 11. 切换到自部署

只改 `models.yaml`，代码不动：

```yaml
providers:
  local-llm:
    api: openai-completions
    base_url: http://vllm:8000/v1
    thinking_style: none            # 先按「不支持思考参数」接入，确认推理框架的参数后再改
    reasoning_passback: false
    models:
      deepseek-ai/DeepSeek-V4.1-Flash:
        capabilities: { chat: true, tools: true, vision: true, json_mode: true }
  local-embed:
    api: openai-completions
    base_url: http://embed:8000/v1
    models:
      Qwen/Qwen3-Embedding-8B:
        capabilities: { embedding: true }
        embedding: { allowed_dimensions: null }   # 不支持 dimensions 参数时，靠启动检查核对维度
roles:
  embedding: { provider: local-embed, model: Qwen/Qwen3-Embedding-8B, dimensions: 1024, query_instruction: "..." }
```

- 自部署的 vLLM / SGLang 要按其文档开启工具调用解析和思考内容解析，否则 `tool_calls`、`reasoning_content` 会混在正文里。这部分参数以推理框架的文档为准。
- 自部署的模型不配 `pricing`，费用记 0（启动时的「未配置价格」告警对自部署模型不输出）。
- 嵌入模型换了（例如从 8B 换成 0.6B）要跑 `cicada reindex`，见记录与检索文档；同一个模型从 API 换成自部署不用重算。

---

## 12. 测试

### 12.1 单元测试（默认运行，不联网）

| 对象 | 用例 |
|---|---|
| `config.py` | §3.3 每一条校验各一个失败样例；`${VAR}` 缺失；未被引用的 provider 缺密钥只告警 |
| `mapping.py` | 各消息类型的映射；`reasoning_passback` 开 / 关；图片 data URL；助手消息带图片抛 `CapabilityError`；严格模式 schema 检查 |
| `StreamAssembler` | 用录制的 chunk 序列回放：只有正文；思考 + 正文；思考 + 两个并行工具调用且参数分多片；`length` 结束；缺 `index` 的兼容服务；最后一个 chunk 带 usage |
| `structured()` | 第一次空白、第二次合格；第一次 JSON 语法错、第二次合格；两次都校验失败抛 `StructuredOutputError`；两次都记账 |
| 重试 | 用 respx 模拟 httpx：429 带 `Retry-After`；503 两次后成功；400 不重试；流式产出事件后断开不重试 |
| `pricing.py` | 边界时刻：周三 08:59:59、09:00:00、11:59:59、12:00:00、13:59:59、14:00:00、17:59:59、18:00:00；周六 10:00；节假日 10:00；UTC 与北京时间跨日 |
| 费用计算 | 有 / 无 `cache_hit_tokens`；嵌入；语音；无价格配置记 0 |
| `volcengine_asr.py` | 每个状态码一份录制的响应（头 + 体）；新旧两种鉴权头；`X-Tt-Logid` 写入；输入格式 / 大小检查 |
| 嵌入 | `embed_query` 的拼接格式；分批与按 `index` 排序；维度不符抛错；超长截断告警 |
| `UsageRecorder` | 插入失败不影响调用结果；取消时记 `CANCELLED`；月度汇总的时区边界（12 月 1 日 00:30 北京时间算 12 月） |

### 12.2 测试替身

`backend/tests/fakes/llm.py` 提供：

- `FakeChatProvider`：按脚本依次返回预设的事件序列或结果，记录收到的请求（用于断言 `reasoning_content` 是否回传、工具定义是否稳定）。
- `FakeEmbedding`：用文本的哈希生成确定的 1024 维向量，相同文本得到相同向量。
- `FakeTranscriber`：返回预设的 `Transcript`。

这些替身用于 platform/llm 自己和各领域**适配器**的测试。领域的用例测试用的是各领域端口的内存实现，不依赖这里。

### 12.3 契约测试（手动运行，联网，花几分钱）

标记为 `@pytest.mark.live`，默认跳过；需要真实密钥，运行 `uv run pytest -m live`。用途是在升级 SDK、服务商改接口或换模型后，确认我们对接口的假设还成立：

1. DeepSeek：开思考 + 带工具的两轮对话，第二轮回传第一轮的 `reasoning_content`，确认不返回 400（同时验证 SDK 会原样发送 dict 里的非标准字段）；再故意不回传，确认返回 400（证明回传规则仍然有效）。
2. DeepSeek：流式时最后一个 chunk 带用量，且有 `prompt_cache_hit_tokens`；同样的长前缀连发两次，第二次命中缓存。
3. DeepSeek：`json_object` 结构化输出；一张小图片的识别。
4. 硅基流动：`dimensions=1024` 返回 1024 维；查询说明拼接后正常返回。
5. 火山引擎：3 秒的 Ogg Opus 样本返回文本和分句；一段静音样本返回 `20000003`。
6. 各 provider 的 `/models` 能列出配置的模型。

运行时加 `--record`，把响应保存到 `backend/tests/fixtures/llm/`，作为 12.1 回放测试的样本。样本里的密钥、请求头里的鉴权信息在保存前删掉。

---

## 13. 待定问题

> 2026-12-07 交叉核对后：本节中涉及跨文档约定的条目，已在[详细设计索引与共用约定第 10 节](2026-12-07-detailed-design-index.md#10-汇总后已统一的决定)统一；用户已确认的决定见该文第 11 节。两处都没有提到的条目，按本节写的默认做法执行。

1. **`GET /api/v1/usage-stats` 的路由放在哪**：它不属于任何业务领域，本文放在 `platform/llm/api.py`，由 `create_app()` 注册。后端架构规范里 platform 不放业务概念，用量统计属于运维信息，判断为可以放；如果希望 platform 不出现路由，可以单独建一个很薄的 `usage` 领域。
2. **`turn_id` 的类型**：本文按 `bigint` 设计 `llm_calls.turn_id`，需要与问答 agent 文档中轮次 ID 的定义保持一致。
3. **接口签名的细化**：比总方案 §5.3 多了 `ctx: CallContext` 参数，转写返回 `Transcript` 而不是字符串。总方案只给了示意，这里按细化后的签名为准。
4. **`usage-stats` 响应里的 `modelStatus`**：总方案 §4.2 只写了「模型调用量和花费」，这里把模型健康状态也放进同一个接口，省掉一个新接口；如果前端希望分开，再拆出 `GET /api/v1/model-status`。
5. **流式用量**：本文按 OpenAI 协议的 `stream_options: {"include_usage": true}` 获取流式用量。DeepSeek 是否支持这个参数，本次没有核对官方文档，由契约测试 2 确认；不支持时改为从最后一个 chunk 读取，仍然没有就按字符数估算并标记。
6. **思考 token 字段**：`completion_tokens_details.reasoning_tokens` 是否由 DeepSeek 返回、思考 token 是否按输出价计费，本次没有核对官方文档，以官方文档为准；拿不到时 `reasoning_tokens` 为空，不影响费用计算。
7. **火山引擎极速版的 `show_utterances`**：极速版文档的样例响应自带 `utterances`，没有单独说明这个参数；标准版有该参数且默认关闭，极速版文档说请求字段同标准版。本文按发送 `show_utterances: true` 设计，以契约测试 5 的结果为准。
8. **价格**：硅基流动 Qwen3-Embedding-8B 的价格来自第三方页面快照，火山引擎极速版的价格列在「历史模型价格」下，都需要在开通时按控制台核对后更新 `models.yaml`。
9. **节假日**：DeepSeek 高峰价不含中国法定节假日，节假日日期需要每年手工维护 `pricing.holidays`；不维护的后果只是节假日的费用估算偏高。
