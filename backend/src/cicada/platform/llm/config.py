"""``models.yaml`` 的格式、加载和静态校验。

加载顺序：读 YAML → 展开 ``${VAR}`` → Pydantic 校验 → 引用和能力校验。任何一步失败都抛
``ModelsConfigError``，进程启动失败并列出哪一项不对。格式说明见模型层详细设计 §3。
"""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from dotenv import dotenv_values
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    SecretStr,
    ValidationError,
    WebsocketUrl,
    model_validator,
)

from cicada.platform.llm.errors import ModelsConfigError
from cicada.platform.llm.types import CHAT_ROLES, ModelCapabilities

ApiName = Literal[
    "openai-completions",
    "openai-chat-audio",
    "volcengine-asr",
    "volcengine-asr-realtime",
    "fake",
]
ThinkingStyle = Literal["deepseek", "none"]
Effort = Literal["low", "high", "max"]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAYS: tuple[Weekday, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

REQUIRED_EMBEDDING_DIMENSIONS = 1024
"""``chunks.embedding`` 的列维度；改它需要迁移表结构。"""

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_VOLC_CREDENTIAL_FIELDS = ("api_key", "app_key", "access_key")
CHAT_AUDIO_FORMATS: frozenset[str] = frozenset({"wav", "mp3"})
"""``openai-chat-audio`` 的 ``input_audio.format`` 只有这两种（火山方舟实测 ogg 返回 400）。"""


class _ConfigModel(BaseModel):
    """配置模型的基类：多写、写错的键直接报错，避免拼写错误被悄悄忽略。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Capabilities(_ConfigModel):
    """模型能力声明。"""

    chat: bool = False
    tools: bool = False
    vision: bool = False
    thinking: bool = False
    json_mode: bool = False
    """``response_format = json_object``。"""
    json_schema: bool = False
    """``response_format = json_schema``（DeepSeek 目前不支持）。"""
    strict_tools: bool = False
    """工具的 strict 模式（DeepSeek 需走 beta 地址，默认不开）。"""
    embedding: bool = False
    asr: bool = False

    def to_neutral(self) -> ModelCapabilities:
        """转换成中性类型。"""
        return ModelCapabilities(**self.model_dump())


class EmbeddingSpec(_ConfigModel):
    """嵌入模型的参数。"""

    allowed_dimensions: list[int] | None = None
    """None：不支持 dimensions 参数，返回维度固定（由启动检查核对）。"""
    max_input_tokens: int = 8192
    batch_size: int = Field(default=16, ge=1)


class AsrSpec(_ConfigModel):
    """语音模型的输入限制。"""

    formats: list[Literal["ogg_opus", "wav", "mp3"]] = Field(min_length=1)
    """支持的格式，按优先顺序：records 转码成第一个 ffmpeg 能产出的格式。"""
    max_seconds: int = Field(ge=1)
    """单次请求的音频时长上限。"""
    max_bytes: int = Field(ge=1)
    """单次请求的音频大小上限。"""
    segment_seconds: int | None = Field(default=None, ge=1)
    """更长的音频由 records 切成不超过这么长的段逐段转写；不填表示不切。"""

    @model_validator(mode="after")
    def _check_segment(self) -> Self:
        if self.segment_seconds is not None and self.segment_seconds > self.max_seconds:
            raise ValueError("segment_seconds 不能超过 max_seconds")
        return self


class ModelSpec(_ConfigModel):
    """一个模型的声明。"""

    capabilities: Capabilities
    context_tokens: int | None = None
    max_output_tokens: int | None = None
    pricing: str | None = None
    """``pricing.tables`` 的键；不填则费用记 0（并告警）。"""
    embedding: EmbeddingSpec | None = None
    asr: AsrSpec | None = None


class ProviderConfig(_ConfigModel):
    """一个模型服务。"""

    api: ApiName
    base_url: HttpUrl | WebsocketUrl | None = None
    """``fake`` 不需要；其它 api 被角色引用时必填（``volcengine-asr-realtime`` 用 ``ws/wss``，其它用 ``http/https``）。"""
    api_key: SecretStr | None = None
    app_key: SecretStr | None = None
    """仅 volcengine-asr 旧版控制台（APP ID）。"""
    access_key: SecretStr | None = None
    """仅 volcengine-asr 旧版控制台（Access Token）。"""
    resource_id: str | None = None
    """仅 volcengine-asr。"""
    thinking_style: ThinkingStyle = "none"
    reasoning_passback: bool = False
    max_tokens_field: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    timeout_s: float = Field(default=120, gt=0)
    """两次读之间的最长等待（流式时就是增量之间的间隔）。"""
    connect_timeout_s: float = Field(default=10, gt=0)
    max_concurrency: int = Field(default=8, ge=1)
    max_retries: int = Field(default=2, ge=0)
    proxy: str | None = None
    extra_body: dict[str, Any] | None = None
    """仅 openai-chat-audio：原样合并进请求体的字段，例如火山方舟关闭思考用
    ``{thinking: {type: disabled}}``。"""
    models: dict[str, ModelSpec]


class ChatRoleConfig(_ConfigModel):
    """对话类角色。"""

    provider: str
    model: str
    thinking: bool = False
    effort: Effort | None = None
    """只在 thinking=true 时有意义。"""
    max_output_tokens: int = Field(default=4096, ge=1)
    timeout_s: float | None = Field(default=None, gt=0)
    """覆盖 provider 的 timeout_s。"""


class EmbeddingRoleConfig(_ConfigModel):
    """嵌入角色。"""

    provider: str
    model: str
    dimensions: int = REQUIRED_EMBEDDING_DIMENSIONS
    """必须等于 ``chunks.embedding`` 的列维度。"""
    query_instruction: str


class AsrRoleConfig(_ConfigModel):
    """语音转写角色。"""

    provider: str
    model: str = "bigmodel"
    enable_itn: bool = True
    """数字、时间等写成阿拉伯数字（火山引擎是请求参数，openai-chat-audio 写进转写指令）。"""
    enable_punc: bool = True
    """加标点（同上）。"""


class Roles(_ConfigModel):
    """全部角色。"""

    agent: ChatRoleConfig
    fast: ChatRoleConfig
    vision: ChatRoleConfig
    reflect: ChatRoleConfig
    embedding: EmbeddingRoleConfig
    asr: AsrRoleConfig

    def referenced_providers(self) -> set[str]:
        """被角色引用的 provider 名。"""
        return {
            self.agent.provider,
            self.fast.provider,
            self.vision.provider,
            self.reflect.provider,
            self.embedding.provider,
            self.asr.provider,
        }


class PriceSet(_ConfigModel):
    """一组单价（元）。token 类按每百万 token，语音按每小时。"""

    input_cache_hit: Decimal | None = None
    input_cache_miss: Decimal | None = None
    output: Decimal | None = None
    input: Decimal | None = None
    """嵌入。"""
    audio_hour: Decimal | None = None
    """语音。"""


class PeakWindow(_ConfigModel):
    """一个高峰时段（左闭右开）。"""

    days: list[Weekday]
    start: time
    end: time

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.end <= self.start:
            raise ValueError("高峰时段的 end 必须晚于 start")
        return self


class PricingTable(_ConfigModel):
    """一个模型的价格表。"""

    unit: Literal["per_million_tokens", "per_audio_hour"]
    schedule: str | None = None
    """``peak_schedules`` 的键；None 表示不分时段，用 ``flat``。"""
    off_peak: PriceSet | None = None
    peak: PriceSet | None = None
    flat: PriceSet | None = None


class Pricing(_ConfigModel):
    """价格配置。"""

    currency: Literal["CNY"] = "CNY"
    timezone: str = "Asia/Shanghai"
    """高峰判定固定按这个时区（北京时间），与 ``user.timezone`` 无关。"""
    holidays: list[date] = Field(default_factory=list)
    """法定节假日不算高峰，需要手工维护。"""
    peak_schedules: dict[str, list[PeakWindow]] = Field(default_factory=dict)
    tables: dict[str, PricingTable] = Field(default_factory=dict)


class ModelsConfig(_ConfigModel):
    """``models.yaml`` 的完整内容。"""

    providers: dict[str, ProviderConfig]
    roles: Roles
    pricing: Pricing = Field(default_factory=Pricing)

    @model_validator(mode="after")
    def _check_references(self) -> Self:
        problems = reference_problems(self)
        if problems:
            raise ValueError("\n".join(problems))
        return self

    def model_spec(self, provider: str, model: str) -> ModelSpec:
        """取模型声明（校验后一定存在）。"""
        return self.providers[provider].models[model]


@dataclass(frozen=True)
class LoadedModelsConfig:
    """加载结果：配置本身和需要告警的问题。"""

    config: ModelsConfig
    warnings: list[str] = field(default_factory=list)
    path: str | None = None


# ---------------------------------------------------------------------------
# 静态校验
# ---------------------------------------------------------------------------


def _check_chat_role(config: ModelsConfig, role_name: str, role: ChatRoleConfig) -> list[str]:
    problems: list[str] = []
    provider = config.providers.get(role.provider)
    if provider is None:
        return [f"roles.{role_name}: provider {role.provider!r} 不存在"]
    spec = provider.models.get(role.model)
    if spec is None:
        return [f"roles.{role_name}: 模型 {role.model!r} 没有在 providers.{role.provider} 里声明"]
    caps = spec.capabilities
    where = f"roles.{role_name}（{role.provider}/{role.model}）"
    if provider.api not in ("openai-completions", "fake"):
        problems.append(
            f"{where}: 对话角色的 provider 必须是 openai-completions，实际 {provider.api}"
        )
    if not caps.chat:
        problems.append(f"{where}: 模型没有 chat 能力")
    if role_name == "agent" and not caps.tools:
        problems.append(f"{where}: agent 的模型必须有 tools 能力")
    if role_name == "vision" and not caps.vision:
        problems.append(f"{where}: vision 的模型必须有 vision 能力")
    if role_name in ("fast", "vision") and not (caps.json_mode or caps.json_schema):
        problems.append(f"{where}: {role_name} 的模型必须有 json_mode 能力")
    if role.thinking:
        if not caps.thinking:
            problems.append(f"{where}: thinking: true，但模型没有 thinking 能力")
        if provider.api != "fake" and provider.thinking_style == "none":
            problems.append(f"{where}: thinking: true，但 provider 的 thinking_style 是 none")
    if role.effort is not None and not role.thinking:
        problems.append(f"{where}: effort 只能用在 thinking: true 的角色上")
    return problems


def _check_embedding_role(config: ModelsConfig) -> list[str]:
    role = config.roles.embedding
    provider = config.providers.get(role.provider)
    if provider is None:
        return [f"roles.embedding: provider {role.provider!r} 不存在"]
    spec = provider.models.get(role.model)
    if spec is None:
        return [f"roles.embedding: 模型 {role.model!r} 没有在 providers.{role.provider} 里声明"]
    problems: list[str] = []
    where = f"roles.embedding（{role.provider}/{role.model}）"
    if provider.api not in ("openai-completions", "fake"):
        problems.append(
            f"{where}: 嵌入角色的 provider 必须是 openai-completions，实际 {provider.api}"
        )
    if not spec.capabilities.embedding:
        problems.append(f"{where}: 模型没有 embedding 能力")
    allowed = spec.embedding.allowed_dimensions if spec.embedding else None
    if allowed and role.dimensions not in allowed:
        problems.append(
            f"{where}: dimensions={role.dimensions} 不在 allowed_dimensions {allowed} 里"
        )
    if role.dimensions != REQUIRED_EMBEDDING_DIMENSIONS:
        problems.append(
            f"{where}: dimensions 必须是 {REQUIRED_EMBEDDING_DIMENSIONS}"
            "（chunks.embedding 是 vector(1024)，改维度需要迁移表结构并重建索引）"
        )
    return problems


def _check_asr_role(config: ModelsConfig) -> list[str]:
    role = config.roles.asr
    provider = config.providers.get(role.provider)
    if provider is None:
        return [f"roles.asr: provider {role.provider!r} 不存在"]
    spec = provider.models.get(role.model)
    if spec is None:
        return [f"roles.asr: 模型 {role.model!r} 没有在 providers.{role.provider} 里声明"]
    problems: list[str] = []
    where = f"roles.asr（{role.provider}/{role.model}）"
    if provider.api not in (
        "volcengine-asr-realtime",
        "volcengine-asr",
        "openai-chat-audio",
        "fake",
    ):
        problems.append(
            f"{where}: 语音角色的 provider 必须是 volcengine-asr-realtime、volcengine-asr 或 openai-chat-audio，"
            f"实际 {provider.api}"
        )
    if not spec.capabilities.asr:
        problems.append(f"{where}: 模型没有 asr 能力")
    if spec.asr is None:
        problems.append(f"{where}: 模型缺少 asr 输入限制（formats、max_seconds、max_bytes）")
    elif provider.api == "openai-chat-audio":
        unsupported = [f for f in spec.asr.formats if f not in CHAT_AUDIO_FORMATS]
        if unsupported:
            problems.append(
                f"{where}: openai-chat-audio 只支持 wav、mp3，formats 里有 {', '.join(unsupported)}"
            )
    if provider.api == "volcengine-asr":
        has_new = provider.api_key is not None
        has_any_old = provider.app_key is not None or provider.access_key is not None
        has_old = provider.app_key is not None and provider.access_key is not None
        if (has_new and has_any_old) or (not has_new and not has_old):
            problems.append(
                f"providers.{role.provider}: api_key（新版控制台）与 app_key + access_key"
                "（旧版控制台）必须二选一（检查对应的环境变量是否已设置）"
            )
        if not provider.resource_id:
            problems.append(f"providers.{role.provider}: 缺少 resource_id")
    if provider.api == "volcengine-asr-realtime":
        if provider.api_key is None:
            problems.append(f"providers.{role.provider}: volcengine-asr-realtime 必须配置 api_key")
        if provider.app_key is not None or provider.access_key is not None:
            problems.append(
                f"providers.{role.provider}: volcengine-asr-realtime 只使用 api_key（X-Api-Key），不需要 app_key / access_key"
            )
        if provider.resource_id is not None:
            problems.append(
                f"providers.{role.provider}: volcengine-asr-realtime 不使用 resource_id"
            )
    return problems


def _check_pricing(config: ModelsConfig) -> list[str]:
    problems: list[str] = []
    pricing = config.pricing
    try:
        ZoneInfo(pricing.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        problems.append(f"pricing.timezone 不是合法的 IANA 时区：{pricing.timezone!r}")
    for key, table in pricing.tables.items():
        if table.schedule is not None:
            if table.schedule not in pricing.peak_schedules:
                problems.append(
                    f"pricing.tables.{key}: schedule {table.schedule!r} 不在 peak_schedules 里"
                )
            if table.peak is None or table.off_peak is None:
                problems.append(f"pricing.tables.{key}: 分时段计价必须同时有 peak 和 off_peak")
        elif table.flat is None:
            problems.append(f"pricing.tables.{key}: 不分时段时必须有 flat")
    for pname, provider in config.providers.items():
        for mname, spec in provider.models.items():
            if spec.pricing is not None and spec.pricing not in pricing.tables:
                problems.append(
                    f"providers.{pname}.models.{mname}: pricing {spec.pricing!r} 不在 pricing.tables 里"
                )
    return problems


def reference_problems(config: ModelsConfig) -> list[str]:
    """静态校验（模型层详细设计 §3.3），返回全部问题；空列表表示通过。"""
    problems: list[str] = []
    for role_name in CHAT_ROLES:
        problems += _check_chat_role(config, role_name, getattr(config.roles, role_name))
    problems += _check_embedding_role(config)
    problems += _check_asr_role(config)
    for name, declared in config.providers.items():
        if declared.extra_body is not None and declared.api != "openai-chat-audio":
            problems.append(f"providers.{name}: extra_body 只用于 openai-chat-audio")
        if declared.base_url is not None and declared.api != "fake":
            scheme = declared.base_url.scheme
            if declared.api == "volcengine-asr-realtime" and scheme not in ("ws", "wss"):
                problems.append(
                    f"providers.{name}: volcengine-asr-realtime 的 base_url 必须是 ws:// 或 wss://"
                )
            elif declared.api != "volcengine-asr-realtime" and scheme not in ("http", "https"):
                problems.append(f"providers.{name}: base_url 必须是 http:// 或 https://")
    for name in sorted(config.roles.referenced_providers()):
        provider = config.providers.get(name)
        if provider is not None and provider.api != "fake" and provider.base_url is None:
            problems.append(f"providers.{name}: 缺少 base_url")
    problems += _check_pricing(config)
    return problems


def config_warnings(config: ModelsConfig) -> list[str]:
    """只需告警的问题：被角色引用、需要计费的模型没有配置价格（费用记 0）。

    ``fake`` 和没有密钥的 provider（通常是自部署）不告警。
    """
    warnings: list[str] = []
    seen: set[tuple[str, str]] = set()
    roles = config.roles
    for role in (roles.agent, roles.fast, roles.vision, roles.reflect, roles.embedding, roles.asr):
        key = (role.provider, role.model)
        if key in seen:
            continue
        seen.add(key)
        provider = config.providers[role.provider]
        spec = provider.models[role.model]
        billable = provider.api != "fake" and (
            provider.api_key is not None or provider.app_key is not None
        )
        if spec.pricing is None and billable:
            warnings.append(f"{role.provider}/{role.model} 没有配置价格，费用记 0")
    return warnings


# ---------------------------------------------------------------------------
# 加载
# ---------------------------------------------------------------------------


def _expand(value: object, environ: Mapping[str, str], missing: list[str]) -> object:
    """递归展开字符串里的 ``${VAR}``；有变量缺失时该值变为 None，缺失的变量名记入 ``missing``。"""
    if isinstance(value, str):
        names = _ENV_RE.findall(value)
        absent = [n for n in names if not environ.get(n)]
        if absent:
            missing.extend(absent)
            return None
        return _ENV_RE.sub(lambda m: environ[m.group(1)], value)
    if isinstance(value, dict):
        return {k: _expand(v, environ, missing) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v, environ, missing) for v in value]
    return value


def _format_validation_error(err: ValidationError) -> list[str]:
    problems: list[str] = []
    for item in err.errors():
        loc = ".".join(str(part) for part in item.get("loc", ()))
        msg = str(item.get("msg", ""))
        msg = msg.removeprefix("Value error, ")
        for line in msg.splitlines():
            problems.append(f"{loc}: {line}" if loc else line)
    return problems


def parse_models_config(
    raw: object, environ: Mapping[str, str] | None = None, *, path: str | None = None
) -> LoadedModelsConfig:
    """校验已经读出的 YAML 内容。

    Args:
        raw: ``yaml.safe_load`` 的结果。
        environ: 展开 ``${VAR}`` 用的环境变量；None 时用 ``os.environ``。
        path: 配置文件路径，只用于错误信息。

    Raises:
        ModelsConfigError: 任何一项不对。
    """
    env = os.environ if environ is None else environ
    if not isinstance(raw, dict):
        raise ModelsConfigError(["顶层必须是一个映射（providers、roles、pricing）"], path=path)
    roles_raw = raw.get("roles")
    referenced = (
        {str(r.get("provider")) for r in roles_raw.values() if isinstance(r, dict)}
        if isinstance(roles_raw, dict)
        else set()
    )
    problems: list[str] = []
    warnings: list[str] = []
    expanded: dict[str, object] = {}
    for key, value in raw.items():
        if key == "providers" and isinstance(value, dict):
            providers: dict[str, object] = {}
            for name, provider_raw in value.items():
                missing: list[str] = []
                providers[name] = _expand(provider_raw, env, missing)
                if isinstance(provider_raw, dict) and provider_raw.get("api") == "volcengine-asr":
                    # 新旧两种控制台的密钥都可以写在配置里，只设置其中一种的环境变量；
                    # 缺哪个由「二选一」校验判断，这里不算错。
                    optional: list[str] = []
                    for field_name in _VOLC_CREDENTIAL_FIELDS:
                        _expand(provider_raw.get(field_name), env, optional)
                    missing = [m for m in missing if m not in optional]
                if missing:
                    message = f"providers.{name} 用到的环境变量没有设置：{', '.join(sorted(set(missing)))}"
                    if name in referenced:
                        problems.append(message)
                    else:
                        warnings.append(f"{message}（没有被角色引用，忽略）")
            expanded[key] = providers
        else:
            missing = []
            expanded[key] = _expand(value, env, missing)
            if missing:
                problems.append(f"{key} 用到的环境变量没有设置：{', '.join(sorted(set(missing)))}")
    if problems:
        raise ModelsConfigError(problems, path=path)
    try:
        config = ModelsConfig.model_validate(expanded)
    except ValidationError as err:
        raise ModelsConfigError(_format_validation_error(err), path=path) from err
    return LoadedModelsConfig(config=config, warnings=warnings + config_warnings(config), path=path)


def load_models_config(path: Path, environ: Mapping[str, str] | None = None) -> LoadedModelsConfig:
    """读取并校验 ``models.yaml``。

    Raises:
        ModelsConfigError: 文件读不到、YAML 格式错误或校验不通过。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise ModelsConfigError([f"读不到配置文件：{err}"], path=str(path)) from err
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as err:
        raise ModelsConfigError([f"YAML 格式错误：{err}"], path=str(path)) from err
    return parse_models_config(
        raw, environ if environ is not None else process_environ(), path=str(path)
    )


def process_environ(dotenv_path: Path = Path(".env")) -> dict[str, str]:
    """``${VAR}`` 的取值来源：进程环境变量，加上工作目录下 ``.env`` 里的值（本地开发用）。

    和 ``Settings`` 读取 ``.env`` 的规则一致：同名时进程环境变量优先；生产环境由 Compose 注入环境变量、
    没有 ``.env`` 文件，结果就是进程环境变量。
    """
    values = {k: v for k, v in dotenv_values(dotenv_path).items() if v is not None}
    values.update(os.environ)
    return values
