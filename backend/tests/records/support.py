"""records 测试共用的替身、文件生成器和组装函数。"""

import asyncio
import io
import itertools
import math
import unicodedata
import zlib
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import text

from cicada.bootstrap import Runtime
from cicada.main import create_app
from cicada.platform.config import Settings
from cicada.platform.jobs import JobContext
from cicada.platform.llm.fake import FakeChatProvider
from cicada.platform.llm.router import ModelRouter
from cicada.platform.llm.testing import fake_chat
from cicada.platform.modules import ModuleBuilder
from cicada.records.adapters.search.jieba_tokenizer import JiebaTokenizer
from cicada.records.app.errors import LinkFetchError, TransientProcessingError
from cicada.records.app.ports import WebFile, WebPage
from cicada.records.module import RecordsSettings, make_builder
from cicada.reminders.module import make_builder as reminders_builder
from tests.reminders.fakes import FakeNotifier

RECORDS = "/api/v1/records"
EMBED_DIMENSIONS = 1024


def records_settings(**overrides: Any) -> RecordsSettings:
    """不读环境变量和 .env 的 records 配置。"""
    values: dict[str, Any] = {"jieba_user_dict": None}
    values.update(overrides)
    return RecordsSettings(_env_file=None, **values)  # type: ignore[call-arg]  # pydantic-settings 参数


# ---------------------------------------------------------------------------
# 替身
# ---------------------------------------------------------------------------


def char_vector(text: str, dimensions: int = EMBED_DIMENSIONS) -> list[float]:
    """按字符（和相邻字符对）哈希到固定维度的词袋向量：字面相近的文本余弦相似度高。"""
    values = [0.0] * dimensions
    chars = [c for c in unicodedata.normalize("NFKC", text.lower()) if not c.isspace()]
    for ch in chars:
        values[zlib.crc32(ch.encode()) % dimensions] += 1.0
    for a, b in itertools.pairwise(chars):
        values[zlib.crc32((a + b).encode()) % dimensions] += 2.0
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [v / norm for v in values]


@dataclass
class CharEmbedder:
    """``Embedder`` 替身：字符词袋向量；``fail`` 为 True 时模拟嵌入服务不可用。"""

    model: str = "test/char-bag@1024"
    fail: bool = False
    calls: list[tuple[list[str], bool]] = field(default_factory=list)

    @property
    def model_id(self) -> str:
        return self.model

    async def embed_documents(
        self, texts: Sequence[str], *, record_id: int | None = None
    ) -> list[list[float]]:
        self.calls.append((list(texts), False))
        if self.fail:
            raise TransientProcessingError("嵌入服务不可用")
        return [char_vector(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        self.calls.append(([text], True))
        if self.fail:
            raise TransientProcessingError("嵌入服务不可用")
        return char_vector(text)


@dataclass
class FakeFetcher:
    """``WebPageFetcher`` 替身：按 URL 返回预设结果（列表时依次返回），异常实例则抛出。"""

    results: dict[str, Any] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)

    async def fetch(self, url: str) -> WebPage | WebFile:
        self.calls.append(url)
        result = self.results.get(url)
        if isinstance(result, list):
            result = result.pop(0) if len(result) > 1 else result[0]
        if result is None:
            raise LinkFetchError("网页返回 404")
        if isinstance(result, BaseException):
            raise result
        assert isinstance(result, WebPage | WebFile)
        return result


# ---------------------------------------------------------------------------
# 生成测试文件
# ---------------------------------------------------------------------------


def _pdf_object(number: int, body: bytes) -> bytes:
    return f"{number} 0 obj\n".encode() + body + b"\nendobj\n"


def make_pdf(pages: Sequence[str | None]) -> bytes:
    """最小的 PDF：每项是一页；字符串是这一页的英文文字（Helvetica），None 是没有文字的空白页（当扫描页）。"""
    count = len(pages)
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids ["
        + b" ".join(f"{4 + 2 * i} 0 R".encode() for i in range(count))
        + f"] /Count {count} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, content in enumerate(pages):
        page_number = 4 + 2 * i
        stream = b""
        if content:
            lines = [b"BT /F1 12 Tf 72 720 Td 14 TL"]
            for line in content.split("\n"):
                escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                lines.append(f"({escaped}) Tj T*".encode())
            lines.append(b"ET")
            stream = b"\n".join(lines)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {page_number + 1} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(_pdf_object(number, body))
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()


def make_encrypted_pdf(text_content: str = "Secret page") -> bytes:
    """加密的 PDF（用户密码非空，空密码打不开）。"""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(make_pdf([text_content]))))
    writer.encrypt(user_password="secret", owner_password="owner", algorithm="AES-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def make_docx(paragraphs: Sequence[str], table: Sequence[Sequence[str]] = ()) -> bytes:
    """python-docx 生成的 DOCX：段落 + 一个表格。"""
    import docx

    document = docx.Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    if table:
        grid = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                grid.cell(r, c).text = value
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def make_jpeg(width: int = 64, height: int = 48, *, gps: bool = False) -> bytes:
    """一张纯色 JPEG；``gps`` 时带 EXIF（含方向和 GPS 信息）。"""
    from PIL import Image

    image = Image.new("RGB", (width, height), (200, 80, 40))
    out = io.BytesIO()
    if gps:
        exif = Image.Exif()
        exif[0x0112] = 6  # 方向：顺时针旋转 90 度
        exif[0x8825] = {1: "N", 2: (30.0, 15.0, 0.0)}  # GPSInfo
        image.save(out, format="JPEG", exif=exif.tobytes())
    else:
        image.save(out, format="JPEG")
    return out.getvalue()


def make_png(width: int = 32, height: int = 32) -> bytes:
    """一张 PNG。"""
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (width, height), (10, 120, 200)).save(out, format="PNG")
    return out.getvalue()


async def make_audio(
    path: Path, *, seconds: float = 1.0, silent: bool = False, fmt: str = "webm"
) -> bytes:
    """用 ffmpeg 生成一段很短的测试音频（正弦波或静音）。"""
    source = "anullsrc=r=16000:cl=mono" if silent else f"sine=frequency=440:duration={seconds}"
    codec = {"webm": ["-c:a", "libopus"], "wav": [], "ogg": ["-c:a", "libopus"]}[fmt]
    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        source,
        "-t",
        str(seconds),
        *codec,
        str(path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode()
    return path.read_bytes()


# ---------------------------------------------------------------------------
# 组装：应用 + 处理任务
# ---------------------------------------------------------------------------


@dataclass
class RecordsHarness:
    """一个装了 records（和可选的 reminders、identity）的应用。"""

    app: FastAPI
    client: httpx.AsyncClient
    fetcher: FakeFetcher
    embedder: CharEmbedder
    notifier: FakeNotifier

    @property
    def runtime(self) -> Runtime:
        runtime = self.app.state.runtime
        assert isinstance(runtime, Runtime)
        return runtime

    @property
    def llm(self) -> ModelRouter:
        assert self.runtime.llm is not None
        return self.runtime.llm

    @property
    def chat(self) -> FakeChatProvider:
        return fake_chat(self.llm)

    async def run_jobs(
        self,
        types: Sequence[str] = ("records.process",),
        *,
        attempt: int = 1,
        max_attempts: int = 5,
    ) -> list[BaseException]:
        """把排队中的这些类型的任务取出来直接执行（相当于 worker），直到没有新任务；返回抛出的异常。"""
        return await run_queued_jobs(
            self.runtime, types, attempt=attempt, max_attempts=max_attempts
        )

    async def process(
        self, record_id: str | int, *, attempt: int = 1, max_attempts: int = 5
    ) -> BaseException | None:
        """直接执行一次 ``records.process``（第 ``attempt`` 次尝试），返回抛出的异常。"""
        handler = self.runtime.job_handlers().get("records.process")
        assert handler is not None
        job = JobContext(0, "records.process", {"record_id": str(record_id)}, attempt, max_attempts)
        try:
            await handler.run(job)
        except Exception as err:
            return err
        return None

    async def upload(
        self,
        name: str,
        data: bytes,
        mime: str = "application/octet-stream",
        *,
        caption: str | None = None,
        headers: Mapping[str, str] | None = None,
        expect: int = 201,
    ) -> dict[str, Any]:
        form = {"caption": caption} if caption is not None else {}
        response = await self.client.post(
            f"{RECORDS}/files", files={"file": (name, data, mime)}, data=form, headers=headers
        )
        assert response.status_code == expect, response.text
        body: dict[str, Any] = response.json()
        return body

    async def event_types(self, record_id: str | int) -> list[str]:
        async with self.runtime.database.transaction() as session:
            rows = await session.execute(
                text(
                    "SELECT type FROM events WHERE subject_type = 'record' AND subject_id = :id "
                    "ORDER BY id"
                ),
                {"id": str(record_id)},
            )
            return [str(r.type) for r in rows]

    async def create(self, text_value: str, **headers: str) -> dict[str, Any]:
        response = await self.client.post(RECORDS, json={"text": text_value}, headers=headers)
        assert response.status_code in (200, 201), response.text
        data: dict[str, Any] = response.json()["data"]
        return data

    async def get(self, record_id: str) -> dict[str, Any]:
        response = await self.client.get(f"{RECORDS}/{record_id}")
        assert response.status_code == 200, response.text
        data: dict[str, Any] = response.json()["data"]
        return data


async def run_queued_jobs(
    runtime: Runtime,
    types: Sequence[str] = ("records.process",),
    *,
    attempt: int = 1,
    max_attempts: int = 5,
) -> list[BaseException]:
    """执行排队中的任务（每轮把它们标成成功再执行，执行中入队的新任务下一轮处理）。"""
    handlers = runtime.job_handlers()
    errors: list[BaseException] = []
    for _ in range(50):
        async with runtime.database.transaction() as session:
            rows = (
                await session.execute(
                    text(
                        "UPDATE jobs SET status = 'succeeded', attempts = attempts + 1 "
                        "WHERE status = 'queued' AND type = ANY(:types) "
                        "RETURNING id, type, payload"
                    ),
                    {"types": list(types)},
                )
            ).all()
        if not rows:
            return errors
        for row in sorted(rows, key=lambda r: int(r.id)):
            handler = handlers.get(str(row.type))
            assert handler is not None
            job = JobContext(int(row.id), str(row.type), dict(row.payload), attempt, max_attempts)
            try:
                await handler.run(job)
            except Exception as err:
                errors.append(err)
    raise AssertionError("任务一直在入队，没有结束")


def records_test_builder(
    *,
    fetcher: FakeFetcher | None = None,
    embedder: CharEmbedder | None = None,
    settings: RecordsSettings | None = None,
    tokenizer: JiebaTokenizer | None = None,
) -> ModuleBuilder:
    """测试用的 records 构建函数（假抓取、字符词袋向量；ffmpeg、jieba、模型 fake 用真的）。"""
    return make_builder(
        settings=settings or records_settings(),
        fetcher=fetcher or FakeFetcher(),
        embedder=embedder or CharEmbedder(),
        tokenizer=tokenizer,
    )


@asynccontextmanager
async def records_app(
    settings: Settings,
    *,
    with_reminders: bool = True,
    extra_builders: Sequence[ModuleBuilder] = (),
    leading_builders: Sequence[ModuleBuilder] = (),
    records: RecordsSettings | None = None,
) -> AsyncIterator[RecordsHarness]:
    """创建应用（走 lifespan）。``with_reminders`` 时先装 reminders（假的通知发送）。"""
    fetcher = FakeFetcher()
    embedder = CharEmbedder()
    notifier = FakeNotifier()
    builders: list[ModuleBuilder] = [*leading_builders]
    if with_reminders:
        builders.append(reminders_builder(notifier=notifier))
    builders.append(records_test_builder(fetcher=fetcher, embedder=embedder, settings=records))
    builders.extend(extra_builders)
    app = create_app(settings, builders=builders)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield RecordsHarness(app, client, fetcher, embedder, notifier)


def iso(value: datetime) -> str:
    """带时区的 ISO 8601。"""
    return value.isoformat()


def tomorrow_nine_beijing(now: datetime | None = None) -> datetime:
    """明天北京时间 09:00（带 +08:00）。"""
    from zoneinfo import ZoneInfo

    zone = ZoneInfo("Asia/Shanghai")
    local = (now or datetime.now(UTC)).astimezone(zone) + timedelta(days=1)
    return local.replace(hour=9, minute=0, second=0, microsecond=0)


def enrichment(
    title: str = "标题",
    *,
    summary: str = "",
    tags: Sequence[str] = (),
    intents: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """脚本化的加工输出（fast 角色的 JSON）。"""
    return {
        "title": title,
        "summary": summary,
        "tags": list(tags),
        "reminder_intents": [dict(i) for i in intents],
        "extensions": {},
    }


def intent(
    title: str,
    fire_at: datetime | str,
    *,
    confidence: float = 0.9,
    rrule: str | None = None,
    advance: list[str] | None = None,
) -> dict[str, Any]:
    """一条提醒意图。"""
    return {
        "title": title,
        "fire_at": fire_at if isinstance(fire_at, str) else fire_at.isoformat(),
        "rrule": rrule,
        "advance": advance or [],
        "note": "",
        "confidence": confidence,
        "evidence": title,
    }
