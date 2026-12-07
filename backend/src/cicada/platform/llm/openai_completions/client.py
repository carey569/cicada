"""每个 provider 一个 ``AsyncOpenAI`` 实例，各自一个 ``httpx.AsyncClient``（代理、超时按 provider 配置）。"""

from typing import Any

import httpx
from openai import AsyncOpenAI

from cicada.platform.llm.config import ProviderConfig

_WRITE_TIMEOUT_S = 30.0
_POOL_TIMEOUT_S = 10.0


def http_timeout(provider: ProviderConfig, read_timeout_s: float | None = None) -> httpx.Timeout:
    """连接、读、写、连接池超时。读超时在流式时表示「两个增量之间最长等多久」。"""
    return httpx.Timeout(
        connect=provider.connect_timeout_s,
        read=read_timeout_s or provider.timeout_s,
        write=_WRITE_TIMEOUT_S,
        pool=_POOL_TIMEOUT_S,
    )


def create_openai_client(provider: ProviderConfig) -> AsyncOpenAI:
    """创建客户端。SDK 自己的重试关掉（由我们控制，避免叠加）；自部署可以没有密钥。"""
    if provider.base_url is None:
        raise ValueError("openai-completions 的 provider 必须配置 base_url")
    http_client = httpx.AsyncClient(proxy=provider.proxy, timeout=http_timeout(provider))
    api_key = provider.api_key.get_secret_value() if provider.api_key else "EMPTY"
    # SDK 接受旧版 httpx.AsyncClient（类型标注只写了 httpx2）；用旧版是为了和 respx 测试替身一致。
    client_arg: Any = http_client
    return AsyncOpenAI(
        base_url=str(provider.base_url),
        api_key=api_key,
        max_retries=0,
        http_client=client_arg,
    )
