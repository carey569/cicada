"""models.yaml 的加载与静态校验（模型层详细设计 §3.3 每一条）。"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cicada.platform.llm.config import load_models_config, parse_models_config
from cicada.platform.llm.errors import ModelsConfigError
from cicada.platform.llm.testing import FAKE_MODELS_CONFIG
from tests.llm.support import (
    ENV,
    VOLC_REALTIME_MODEL,
    VOLC_REALTIME_URL,
    ark_raw_config,
    raw_config,
    volc_realtime_raw_config,
)

BACKEND = Path(__file__).resolve().parents[2]


def problems_of(raw: dict[str, Any], env: dict[str, str] | None = None) -> str:
    with pytest.raises(ModelsConfigError) as info:
        parse_models_config(raw, ENV if env is None else env)
    return str(info.value)


def test_production_config_loads_with_keys() -> None:
    loaded = load_models_config(BACKEND / "config" / "models.yaml", ENV)
    config = loaded.config
    assert config.roles.agent.model == "deepseek-flash"
    assert config.roles.agent.thinking is True
    assert config.roles.agent.effort == "high"
    assert config.roles.fast.thinking is False
    assert config.roles.embedding.provider == "venus"
    assert config.roles.embedding.model == "qwen/text-embedding-v4"
    assert config.roles.embedding.dimensions == 1024
    assert config.roles.asr.provider == "volcengine-asr-realtime"
    assert config.roles.asr.model == VOLC_REALTIME_MODEL
    deepseek = config.providers["deepseek"]
    assert str(deepseek.base_url) == "https://api.deepseek.com/"
    assert deepseek.api_key is not None
    assert deepseek.api_key.get_secret_value() == "sk-deepseek-test"
    assert deepseek.reasoning_passback is True
    realtime = config.providers["volcengine-asr-realtime"]
    assert realtime.api == "volcengine-asr-realtime"
    assert str(realtime.base_url) == VOLC_REALTIME_URL
    assert realtime.api_key is not None
    assert realtime.api_key.get_secret_value() == "volc-test-key"
    asr = realtime.models[VOLC_REALTIME_MODEL].asr
    assert asr is not None
    assert asr.formats == ["ogg_opus", "mp3", "wav"]
    assert (asr.max_seconds, asr.segment_seconds) == (7200, 300)
    assert realtime.models[VOLC_REALTIME_MODEL].pricing == "volc-asr-realtime-2-0"
    assert "ark" not in config.providers  # 备选，默认注释掉
    assert "volcengine-asr" not in config.providers  # 备选，默认注释掉
    assert loaded.warnings == []


def test_production_config_without_keys_fails() -> None:
    with pytest.raises(ModelsConfigError, match="DEEPSEEK_API_KEY"):
        load_models_config(BACKEND / "config" / "models.yaml", {})
    without_volc = {k: v for k, v in ENV.items() if k != "VOLC_ASR_API_KEY"}
    with pytest.raises(ModelsConfigError, match="VOLC_ASR_API_KEY"):
        load_models_config(BACKEND / "config" / "models.yaml", without_volc)


def test_volc_realtime_asr_config_is_accepted() -> None:
    loaded = parse_models_config(volc_realtime_raw_config(), ENV)
    assert loaded.config.roles.asr.provider == "volcengine-asr-realtime"
    assert loaded.warnings == []


def test_ark_asr_config_is_accepted() -> None:
    loaded = parse_models_config(ark_raw_config(), ENV)
    assert loaded.config.roles.asr.provider == "ark"
    assert loaded.warnings == []


def test_fake_config_needs_no_keys_and_matches_testing_helper() -> None:
    loaded = load_models_config(BACKEND / "config" / "models.fake.yaml", {})
    helper = parse_models_config(dict(FAKE_MODELS_CONFIG), {}).config
    assert loaded.warnings == []
    for role in ("agent", "fast", "vision", "reflect", "embedding", "asr"):
        file_role = getattr(loaded.config.roles, role)
        helper_role = getattr(helper.roles, role)
        assert (file_role.provider, file_role.model) == (helper_role.provider, helper_role.model)
    assert {p.api for p in loaded.config.providers.values()} == {"fake"}


def test_unreferenced_provider_missing_key_only_warns() -> None:
    raw = raw_config()
    raw["providers"]["spare"] = {
        "api": "openai-completions",
        "base_url": "https://example.com/v1",
        "api_key": "${SPARE_KEY}",
        "models": {"m": {"capabilities": {"chat": True}}},
    }
    loaded = parse_models_config(raw, ENV)
    assert any("SPARE_KEY" in w for w in loaded.warnings)
    assert loaded.config.providers["spare"].api_key is None


def test_missing_file_and_bad_yaml(tmp_path: Path) -> None:
    with pytest.raises(ModelsConfigError, match="读不到"):
        load_models_config(tmp_path / "nope.yaml", {})
    bad = tmp_path / "bad.yaml"
    bad.write_text("providers: [", encoding="utf-8")
    with pytest.raises(ModelsConfigError, match="YAML"):
        load_models_config(bad, {})


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    def apply(raw: dict[str, Any]) -> None:
        *parents, last = path.split("/")
        node = raw
        for key in parents:
            node = node[key]
        if value is _DELETE:
            del node[last]
        else:
            node[last] = value

    return apply


_DELETE = object()
DS_CAPS = "providers/deepseek/models/deepseek-flash/capabilities"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_set("roles/fast/provider", "nobody"), "provider 'nobody' 不存在"),
        (_set("roles/fast/model", "deepseek-chat"), "没有在 providers.deepseek 里声明"),
        (_set(f"{DS_CAPS}/tools", False), "agent 的模型必须有 tools 能力"),
        (_set(f"{DS_CAPS}/vision", False), "vision 的模型必须有 vision 能力"),
        (_set(f"{DS_CAPS}/json_mode", False), "fast 的模型必须有 json_mode 能力"),
        (_set(f"{DS_CAPS}/thinking", False), "模型没有 thinking 能力"),
        (_set("providers/deepseek/thinking_style", "none"), "thinking_style 是 none"),
        (_set("roles/fast/effort", "high"), "effort 只能用在 thinking: true 的角色上"),
        (_set("roles/embedding/dimensions", 768), "不在 allowed_dimensions"),
        (_set("roles/embedding/dimensions", 512), "dimensions 必须是 1024"),
        (
            _set("roles/asr", {"provider": "deepseek", "model": "deepseek-flash"}),
            "必须是 volcengine-asr-realtime、volcengine-asr 或 openai-chat-audio",
        ),
        (_set("providers/deepseek/extra_body", {"x": 1}), "extra_body 只用于 openai-chat-audio"),
        (
            _set("providers/volcengine-asr/models/bigmodel/asr/segment_seconds", 9000),
            "segment_seconds 不能超过 max_seconds",
        ),
        (
            _set("providers/volcengine-asr/models/bigmodel/asr/formats", []),
            "at least 1 item",
        ),
        (_set("providers/volcengine-asr/app_key", "x"), "必须二选一"),
        (_set("providers/volcengine-asr/api_key", _DELETE), "必须二选一"),
        (_set("providers/volcengine-asr/resource_id", _DELETE), "缺少 resource_id"),
        (_set("providers/deepseek/base_url", _DELETE), "缺少 base_url"),
        (
            _set("providers/deepseek/models/deepseek-flash/pricing", "nope"),
            "pricing 'nope' 不在 pricing.tables 里",
        ),
        (
            _set("pricing/tables/deepseek-flash/schedule", "weekend"),
            "schedule 'weekend' 不在 peak_schedules 里",
        ),
        (_set("pricing/timezone", "Mars/Olympus"), "不是合法的 IANA 时区"),
        (_set("roles/fast/thinkng", True), "Extra inputs are not permitted"),
        (
            _set(
                "roles/embedding",
                {"provider": "volcengine-asr", "model": "bigmodel", "query_instruction": "q"},
            ),
            "嵌入角色的 provider 必须是",
        ),
    ],
)
def test_static_checks(change: Callable[[dict[str, Any]], None], message: str) -> None:
    raw = raw_config()
    change(raw)
    assert message in problems_of(raw)


def test_embedding_model_without_embedding_capability() -> None:
    raw = raw_config()
    raw["providers"]["siliconflow"]["models"]["Qwen/Qwen3-Embedding-8B"]["capabilities"] = {
        "chat": True
    }
    assert "模型没有 embedding 能力" in problems_of(raw)


def test_referenced_provider_missing_env_fails() -> None:
    env = {k: v for k, v in ENV.items() if k != "SILICONFLOW_API_KEY"}
    assert "SILICONFLOW_API_KEY" in problems_of(raw_config(), env)


def test_multiple_problems_are_all_reported() -> None:
    raw = raw_config()
    raw["roles"]["fast"]["effort"] = "low"
    raw["pricing"]["timezone"] = "Nowhere/City"
    message = problems_of(raw)
    assert "effort" in message
    assert "IANA" in message


def test_missing_pricing_warns_for_billable_model() -> None:
    raw = raw_config()
    del raw["providers"]["deepseek"]["models"]["deepseek-flash"]["pricing"]
    loaded = parse_models_config(raw, ENV)
    assert loaded.warnings == ["deepseek/deepseek-flash 没有配置价格，费用记 0"]


def test_self_hosted_without_key_does_not_warn_about_pricing() -> None:
    raw = raw_config()
    raw["providers"]["local"] = {
        "api": "openai-completions",
        "base_url": "http://vllm:8000/v1",
        "models": {
            "local-model": {
                "capabilities": {"chat": True, "tools": True, "vision": True, "json_mode": True}
            }
        },
    }
    raw["roles"]["fast"] = {"provider": "local", "model": "local-model"}
    loaded = parse_models_config(raw, ENV)
    assert loaded.warnings == []


def test_peak_window_order_is_validated() -> None:
    raw = raw_config()
    raw["pricing"]["peak_schedules"]["deepseek"][0]["end"] = "08:00"
    assert "end 必须晚于 start" in problems_of(raw)


def test_ark_rejects_formats_it_cannot_take() -> None:
    raw = ark_raw_config(formats=["ogg_opus", "mp3"])
    assert "openai-chat-audio 只支持 wav、mp3，formats 里有 ogg_opus" in problems_of(raw)


def test_volc_realtime_static_checks() -> None:
    no_key = volc_realtime_raw_config()
    del no_key["providers"]["volcengine-asr-realtime"]["api_key"]
    assert "必须配置 api_key" in problems_of(no_key)

    http_url = volc_realtime_raw_config()
    http_url["providers"]["volcengine-asr-realtime"]["base_url"] = "https://example.com/realtime"
    assert "base_url 必须是 ws:// 或 wss://" in problems_of(http_url)

    ws_for_http = raw_config()
    ws_for_http["providers"]["deepseek"]["base_url"] = "wss://api.deepseek.com"
    assert "base_url 必须是 http:// 或 https://" in problems_of(ws_for_http)

    with_old_creds = volc_realtime_raw_config()
    with_old_creds["providers"]["volcengine-asr-realtime"]["app_key"] = "app"
    assert "只使用 api_key" in problems_of(with_old_creds)

    with_res_id = volc_realtime_raw_config()
    with_res_id["providers"]["volcengine-asr-realtime"]["resource_id"] = "volc.seedasr.sauc"
    assert "不使用 resource_id" in problems_of(with_res_id)


def _volc_with_all_key_refs() -> dict[str, Any]:
    """和 models.yaml 里注释掉的备选一样：三种密钥都引用环境变量，只设置其中一种。"""
    raw = raw_config()
    provider = raw["providers"]["volcengine-asr"]
    provider["app_key"] = "${VOLC_ASR_APP_ID}"
    provider["access_key"] = "${VOLC_ASR_ACCESS_TOKEN}"
    return raw


def test_volcengine_old_console_keys_from_env() -> None:
    env = {
        **{k: v for k, v in ENV.items() if k != "VOLC_ASR_API_KEY"},
        "VOLC_ASR_APP_ID": "app",
        "VOLC_ASR_ACCESS_TOKEN": "token",
    }
    provider = parse_models_config(_volc_with_all_key_refs(), env).config.providers[
        "volcengine-asr"
    ]
    assert provider.api_key is None
    assert provider.app_key is not None
    assert provider.app_key.get_secret_value() == "app"


def test_volcengine_without_any_keys_fails_with_hint() -> None:
    env = {k: v for k, v in ENV.items() if k != "VOLC_ASR_API_KEY"}
    assert "二选一" in problems_of(_volc_with_all_key_refs(), env)


def test_volcengine_both_consoles_fails() -> None:
    env = {**ENV, "VOLC_ASR_APP_ID": "app", "VOLC_ASR_ACCESS_TOKEN": "token"}
    assert "二选一" in problems_of(_volc_with_all_key_refs(), env)
