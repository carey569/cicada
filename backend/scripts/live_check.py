"""用真实密钥逐个调用各模型角色，确认能用、输出符合预期（本地联调和部署后验收用）。

用法（在 backend/ 下，密钥放在 .env 或环境变量里）::

    uv run python scripts/live_check.py              # 用 CICADA_MODELS_CONFIG（默认 config/models.yaml）
    uv run python scripts/live_check.py --audio a.mp3  # 指定一段语音（.mp3 / .wav / .ogg，要是 ASR 模型支持的格式）

每一项打印「通过 / 失败」和要点；最后打印这次调用的 token 用量和估算费用（来自 llm_calls）。
不传 --audio 时，在 macOS 上用 ``say`` 合成一句中文，ffmpeg 转成 ASR 模型配置里的第一个格式
（16 kHz 单声道；默认豆包流式语音识别 2.0 是 ogg_opus）；做不到就记为失败。
费用：全部跑一遍通常不到 0.1 元。
"""

import argparse
import asyncio
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import text

from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.llm.router import ModelRouter, load_model_router
from cicada.platform.llm.types import (
    AudioFormat,
    CallContext,
    ChatRequest,
    Completed,
    ImagePart,
    ReasoningDelta,
    SystemMessage,
    TextDelta,
    TextPart,
    ToolCallReady,
    ToolMessage,
    ToolSpec,
    UserMessage,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
PHOTO = BACKEND_DIR.parent / "frontend" / "e2e" / "fixtures" / "photo.png"
SPOKEN = "明天下午三点提醒我给妈妈打电话"

results: list[tuple[str, bool, str]] = []


def report(name: str, ok: bool, detail: str) -> None:
    """记录并打印一项结果。"""
    results.append((name, ok, detail))
    print(f"{'通过' if ok else '失败'}  {name}：{detail}", flush=True)


async def check(name: str, run: Callable[[], Awaitable[str]]) -> None:
    """运行一项检查；抛异常算失败。"""
    started = time.monotonic()
    try:
        detail = await run()
        report(name, True, f"{detail}（{time.monotonic() - started:.1f} 秒）")
    except Exception as err:  # 联调脚本：任何异常都记为失败继续下一项
        report(name, False, f"{type(err).__name__}: {err}")


SEARCH_TOOL = ToolSpec(
    name="search_records",
    description="检索用户自己的记录。用户问到自己记过的内容时调用。",
    parameters={
        "type": "object",
        "properties": {"query": {"type": "string", "description": "检索词"}},
        "required": ["query"],
        "additionalProperties": False,
    },
)


async def agent_with_tools(router: ModelRouter) -> str:
    """agent 角色：流式 + 思考 + 工具调用，两步（回传 reasoning_content 和工具结果）。"""
    ctx = CallContext(purpose="ops.live_check")
    messages: list = [
        SystemMessage("你是用户的私人助理。回答优先依据用户的记录，用 [#记录id] 标注出处。"),
        UserMessage("我上周记的那家火锅店叫什么？"),
    ]
    reasoning, calls = 0, []
    first = None
    async for event in router.chat("agent").stream(
        ChatRequest(messages=tuple(messages), tools=(SEARCH_TOOL,)), ctx
    ):
        if isinstance(event, ReasoningDelta):
            reasoning += len(event.text)
        elif isinstance(event, ToolCallReady):
            calls.append(event.call)
        elif isinstance(event, Completed):
            first = event.result
    if first is None or not calls:
        raise AssertionError("第一步没有调用 search_records")
    messages.append(first.message)
    for call in calls:
        messages.append(
            ToolMessage(
                tool_call_id=call.id,
                content=json.dumps(
                    [
                        {
                            "id": "42",
                            "title": "周五和同事吃火锅",
                            "snippet": "去了巷子里的老码头火锅，毛肚很好",
                        }
                    ],
                    ensure_ascii=False,
                ),
            )
        )
    answer = ""
    async for event in router.chat("agent").stream(
        ChatRequest(messages=tuple(messages), tools=(SEARCH_TOOL,)), ctx
    ):
        if isinstance(event, TextDelta):
            answer += event.text
    if "老码头" not in answer:
        raise AssertionError(f"回答没用上工具结果：{answer[:80]}")
    cited = "[#42]" in answer
    return f"思考 {reasoning} 字、工具 {calls[0].name}({calls[0].arguments})，回答「{answer[:40]}…」，引用{'有' if cited else '缺失'}"


class Enrichment(BaseModel):
    """简化版的记录加工结果。"""

    title: str = Field(description="不超过 20 字的标题")
    tags: list[str] = Field(description="不超过 3 个标签")
    reminder_title: str | None = Field(
        description="如果文字里有要提醒的事，提醒的标题；没有为 null"
    )
    reminder_time: str | None = Field(description="提醒时间，ISO 8601，带 +08:00；没有为 null")


async def fast_structured(router: ModelRouter) -> str:
    """fast 角色：JSON 模式结构化输出 + 校验。"""
    result = await router.chat("fast").structured(
        ChatRequest(
            messages=(
                SystemMessage(
                    "当前时间：2026-12-08 10:00（Asia/Shanghai）。从用户记录中提取信息。"
                ),
                UserMessage(f"随手记：{SPOKEN}，还有周末去爬黄山"),
            )
        ),
        Enrichment,
        CallContext(purpose="ops.live_check"),
    )
    if not result.reminder_time or "2026-12-09T15:00" not in result.reminder_time:
        raise AssertionError(f"提醒时间不对：{result.reminder_time}")
    return f"标题「{result.title}」，标签 {result.tags}，提醒「{result.reminder_title}」@{result.reminder_time}"


async def vision(router: ModelRouter) -> str:
    """vision 角色：读一张图片。"""
    image = PHOTO.read_bytes()
    result = await router.chat("vision").complete(
        ChatRequest(
            messages=(
                UserMessage(
                    (
                        ImagePart(data=image, mime="image/png"),
                        TextPart("用一句话描述这张图片，并抄录其中的文字（没有就说没有）。"),
                    )
                ),
            )
        ),
        CallContext(purpose="ops.live_check"),
    )
    content = (result.message.content or "").strip()
    if not content:
        raise AssertionError("没有返回描述")
    return f"「{content[:60]}」"


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


async def embedding(router: ModelRouter) -> str:
    """embedding 角色：维度 1024，相关文档比无关文档更接近查询。"""
    ctx = CallContext(purpose="ops.live_check")
    docs = ["周五和同事去老码头吃火锅，毛肚很好", "季度计划下周一发给老王"]
    vectors = await router.embedding().embed_documents(docs, ctx)
    query = await router.embedding().embed_query("上次吃火锅的店", ctx)
    if len(query) != 1024:
        raise AssertionError(f"维度是 {len(query)}，不是 1024")
    related, unrelated = _cosine(query, vectors[0]), _cosine(query, vectors[1])
    if related <= unrelated:
        raise AssertionError(f"相关 {related:.3f} 不高于无关 {unrelated:.3f}")
    return f"1024 维；相关 {related:.3f} > 无关 {unrelated:.3f}"


# 和 records 的 ffmpeg 转码参数一致（records/adapters/media/ffmpeg.py）
ENCODINGS: dict[AudioFormat, tuple[str, list[str]]] = {
    "mp3": (".mp3", ["-c:a", "libmp3lame", "-b:a", "32k"]),
    "ogg_opus": (".ogg", ["-c:a", "libopus", "-b:a", "24k", "-application", "voip"]),
    "wav": (".wav", ["-c:a", "pcm_s16le"]),
}
SUFFIX_FORMATS: dict[str, AudioFormat] = {".mp3": "mp3", ".ogg": "ogg_opus", ".wav": "wav"}


def synthesize_speech(target: Path, fmt: AudioFormat) -> bool:
    """macOS：say 合成中文 → ffmpeg 转成 16 kHz 单声道的 ``fmt``。"""
    if not (shutil.which("say") and shutil.which("ffmpeg")):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        aiff = Path(tmp) / "speech.aiff"
        subprocess.run(["say", "-v", "Tingting", "-o", str(aiff), SPOKEN], check=False)
        if not aiff.exists():
            subprocess.run(["say", "-o", str(aiff), SPOKEN], check=False)
        if not aiff.exists():
            return False
        done = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(aiff),
                "-ac",
                "1",
                "-ar",
                "16000",
                *ENCODINGS[fmt][1],
                str(target),
            ],
            check=False,
        )
        return done.returncode == 0 and target.exists()


def probe_duration_ms(path: Path) -> int | None:
    """ffprobe 读时长（毫秒）；读不到返回 None。"""
    if not shutil.which("ffprobe"):
        return None
    done = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return round(float(done.stdout.strip()) * 1000)
    except ValueError:
        return None


async def asr(router: ModelRouter, audio_path: Path, fmt: AudioFormat) -> str:
    """asr 角色：转写一段中文语音。"""
    duration_ms = probe_duration_ms(audio_path)
    transcript = await router.asr().transcribe(
        audio_path.read_bytes(),
        fmt,
        CallContext(purpose="ops.live_check"),
        duration_ms=duration_ms,
    )
    if "妈妈" not in transcript.text:
        raise AssertionError(f"转写结果：{transcript.text!r}")
    seconds = f"{transcript.duration_ms / 1000:.1f} 秒 " if transcript.duration_ms else ""
    return f"{fmt} {seconds}→「{transcript.text}」"


async def usage_summary(database: Database, since: float) -> None:
    """打印这次脚本产生的 llm_calls 汇总。"""
    async with database.session_factory() as session:
        rows = await session.execute(
            text(
                "SELECT role, count(*) AS calls, sum(input_tokens) AS input, "
                "sum(output_tokens) AS output, sum(cost_cny) AS cost "
                "FROM llm_calls WHERE purpose = 'ops.live_check' "
                "AND created_at >= to_timestamp(:since) GROUP BY role ORDER BY role"
            ),
            {"since": since},
        )
        print("\n用量（llm_calls）：")
        for row in rows:
            print(
                f"  {row.role:<10} {row.calls} 次  输入 {row.input}  输出 {row.output}  费用 {row.cost}"
            )


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--audio", type=Path, help="语音文件（.mp3 / .wav / .ogg，要是 ASR 模型支持的格式）"
    )
    args = parser.parse_args()

    settings = Settings()
    database = Database(settings.database_url, application_name="cicada-live-check")
    router = load_model_router(settings.models_config, session_factory=database.session_factory)
    started = time.time()
    print(f"模型配置：{settings.models_config}\n", flush=True)
    try:
        await check("agent：流式 + 思考 + 工具调用两步", lambda: agent_with_tools(router))
        await check("fast：结构化输出（提醒时间换算）", lambda: fast_structured(router))
        await check("vision：图片理解", lambda: vision(router))
        await check("embedding：Qwen3-Embedding 1024 维", lambda: embedding(router))
        asr_info = router.asr().info
        asr_name = f"asr：语音转写（{asr_info.provider}/{asr_info.model}）"
        with tempfile.TemporaryDirectory() as tmp:
            if args.audio:
                audio = args.audio
                fmt = SUFFIX_FORMATS.get(audio.suffix.lower(), "mp3")
            else:
                fmt = router.asr().input_spec.formats[0]
                audio = Path(tmp) / f"speech{ENCODINGS[fmt][0]}"
            if args.audio or synthesize_speech(audio, fmt):
                await check(asr_name, lambda: asr(router, audio, fmt))
            else:
                report(asr_name, False, "没有测试音频（用 --audio 指定）")
        await usage_summary(database, started)
    finally:
        await router.aclose()
        await database.dispose()
    failed = [name for name, ok, _ in results if not ok]
    print(f"\n结果：{len(results) - len(failed)} 项通过，{len(failed)} 项失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
