"""图片预处理（Pillow，阻塞调用，放线程里执行）：按 EXIF 旋转 → 转 RGB → GIF 取第一帧 →
长边缩到 2048 像素 → 重新编码为 JPEG（质量 85），丢弃全部 EXIF（照片里的 GPS 位置不发给模型服务）。"""

import io
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from cicada.platform.images import enable_heif

enable_heif()

MAX_SIDE = 2048
JPEG_QUALITY = 85
MAX_PIXELS = 50_000_000


class ImageDecodeError(Exception):
    """图片打不开（损坏或格式不支持）。"""


def to_model_jpeg(data: bytes, *, max_side: int = MAX_SIDE) -> bytes:
    """预处理成发给模型的 JPEG。

    Raises:
        ImageDecodeError: 图片打不开或像素超过上限。
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise ImageDecodeError("图片像素超过上限")
                image.seek(0)  # GIF / APNG 取第一帧
                # JPEG 直接按缩小的比例解码（结果仍不小于目标尺寸），原图很大时省内存、省时间
                image.draft("RGB", (max_side, max_side))
                frame = ImageOps.exif_transpose(image) or image
                rgb = frame.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombWarning) as err:
        raise ImageDecodeError(str(err)) from err
    except Image.DecompressionBombError as err:
        raise ImageDecodeError("图片像素超过上限") from err
    rgb.thumbnail((max_side, max_side))
    out = io.BytesIO()
    rgb.save(out, format="JPEG", quality=JPEG_QUALITY)  # 新建的图片不带 EXIF
    return out.getvalue()
