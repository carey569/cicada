"""照片的 dHash、EXIF 拍摄时间和缩略图（Pillow，阻塞调用放线程里执行）。照片相册设计 §2、§4.1、§5。

只读 EXIF 里的拍摄时间，不读 GPS。
"""

import asyncio
import io
import logging
import os
import re
import warnings
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageOps, UnidentifiedImageError

from cicada.platform.files import FileStorage
from cicada.records.app.ports import PhotoInspection

from .images import MAX_PIXELS

logger = logging.getLogger(__name__)

EXIF_IFD = 0x8769
DATETIME = 0x0132
DATETIME_ORIGINAL = 0x9003
OFFSET_TIME_ORIGINAL = 0x9011
HASH_SIZE = 8
THUMB_SIDE = 480
PREVIEW_SIDE = 2048
"""预览图的长边（记录详情页显示 HEIC 原图时用）。"""
THUMB_QUALITY = 80
THUMB_DIR = "thumbs"
_EXIF_TIME = re.compile(r"^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})")
_OFFSET = re.compile(r"^([+-])(\d{2}):(\d{2})$")
_DECODE_ERRORS = (
    UnidentifiedImageError,
    OSError,
    ValueError,
    Image.DecompressionBombError,
    Image.DecompressionBombWarning,
)


def _open(data: bytes) -> Image.Image:
    """打开图片；像素超过上限时抛 ``Image.DecompressionBombError``。"""
    image = Image.open(io.BytesIO(data))
    if image.width * image.height > MAX_PIXELS:
        image.close()
        raise Image.DecompressionBombError("图片像素超过上限")
    return image


def dhash(image: Image.Image) -> int:
    """64 位差值哈希：转灰度缩到 9×8，每行相邻像素左边更亮记 1。返回有符号整数（能直接存 bigint）。"""
    small = image.convert("L").resize((HASH_SIZE + 1, HASH_SIZE), Image.Resampling.LANCZOS)
    pixels = small.tobytes()
    bits = 0
    for row in range(HASH_SIZE):
        for col in range(HASH_SIZE):
            left = pixels[row * (HASH_SIZE + 1) + col]
            right = pixels[row * (HASH_SIZE + 1) + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return bits - (1 << 64) if bits >= 1 << 63 else bits


def parse_exif_time(raw: object, offset: object, zone: tzinfo) -> datetime | None:
    """EXIF 的 ``YYYY:MM:DD HH:MM:SS`` → 带时区的时间；``offset``（如 ``+08:00``）缺失时按 ``zone``。"""
    if not isinstance(raw, str):
        return None
    match = _EXIF_TIME.match(raw.strip("\x00 "))
    if match is None:
        return None
    try:
        year, month, day, hour, minute, second = (int(part) for part in match.groups())
        naive = datetime(year, month, day, hour, minute, second)
    except ValueError:  # 全 0 的占位时间等
        return None
    found = _OFFSET.match(offset.strip("\x00 ")) if isinstance(offset, str) else None
    if found is not None:
        sign = -1 if found.group(1) == "-" else 1
        delta = timedelta(hours=int(found.group(2)), minutes=int(found.group(3)))
        return naive.replace(tzinfo=timezone(sign * delta))
    return naive.replace(tzinfo=zone)


def read_taken_at(image: Image.Image, zone: tzinfo) -> datetime | None:
    """EXIF 里的拍摄时间：优先 ``DateTimeOriginal``，没有时用 ``DateTime``。"""
    exif = image.getexif()
    details = exif.get_ifd(EXIF_IFD)
    raw = details.get(DATETIME_ORIGINAL) or exif.get(DATETIME)
    return parse_exif_time(raw, details.get(OFFSET_TIME_ORIGINAL), zone)


def inspect_bytes(data: bytes, zone: tzinfo) -> PhotoInspection:
    """算 dHash、读拍摄时间；打不开的图片两项都为 None。"""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with _open(data) as image:
                taken_at = read_taken_at(image, zone)
                image.draft("L", (64, 64))  # JPEG 直接按缩小的尺寸解码，快很多
                upright = ImageOps.exif_transpose(image) or image
                return PhotoInspection(dhash=dhash(upright), taken_at=taken_at)
    except _DECODE_ERRORS as err:
        logger.info("图片打不开，跳过 dHash：%s", err)
        return PhotoInspection(dhash=None, taken_at=None)


class PillowPhotoInspector:
    """``PhotoInspector`` 的实现。"""

    async def inspect(self, data: bytes, *, zone: ZoneInfo) -> PhotoInspection:
        """在线程里检查一张图片。"""
        return await asyncio.to_thread(inspect_bytes, data, zone)


def make_thumbnail(source: Path, target: Path, *, side: int = THUMB_SIDE) -> bool:
    """生成长边不超过 ``side`` 的 JPEG 缩略图（先写临时文件再改名）；打不开时返回 False。"""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with _open(source.read_bytes()) as image:
                image.draft("RGB", (side * 2, side * 2))
                image.seek(0)  # GIF / APNG 取第一帧
                upright = ImageOps.exif_transpose(image) or image
                if upright.mode in ("RGBA", "LA", "P"):
                    rgba = upright.convert("RGBA")
                    rgb = Image.new("RGB", rgba.size, (255, 255, 255))
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                else:
                    rgb = upright.convert("RGB")
                rgb.thumbnail((side, side))
                target.parent.mkdir(parents=True, exist_ok=True)
                partial = target.with_name(f"{target.name}.{os.getpid()}.part")
                rgb.save(partial, format="JPEG", quality=THUMB_QUALITY)
                partial.replace(target)
                return True
    except _DECODE_ERRORS as err:
        logger.info("生成缩略图失败 %s：%s", source.name, err)
        return False


class CachedThumbnailMaker:
    """``ThumbnailMaker`` 的实现：缩略图按原文件 sha256 缓存在 ``tmp/thumbs/`` 下。

    每日维护会删掉一天没动过的临时文件；这里每次命中都更新修改时间，常看的缩略图一直留着。
    """

    def __init__(self, storage: FileStorage, *, side: int = THUMB_SIDE) -> None:
        self._storage = storage
        self._side = side

    async def thumbnail(self, file_id: int) -> Path | None:
        """返回缩略图路径，没有就先生成；原文件丢失或打不开时返回 None。"""
        stored = await self._storage.get(file_id)
        if stored is None:
            return None
        target = self._storage.tmp_dir / THUMB_DIR / f"{stored.sha256}-{self._side}.jpg"
        if await asyncio.to_thread(_touch_if_exists, target):
            return target
        source = self._storage.path_of(stored)
        if not await asyncio.to_thread(source.is_file):
            return None
        made = await asyncio.to_thread(make_thumbnail, source, target, side=self._side)
        return target if made else None


def _touch_if_exists(path: Path) -> bool:
    try:
        os.utime(path)
    except FileNotFoundError:
        return False
    return True
