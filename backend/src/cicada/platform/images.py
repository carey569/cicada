"""Pillow 的 HEIF / HEIC 支持。

iPhone 拍的照片默认是 HEIC。用到 Pillow 打开用户图片的模块在导入时调用 ``enable_heif()``，
之后 ``Image.open`` 就能直接打开 HEIC（pillow-heif 注册为 Pillow 插件，全进程生效）。
"""

import functools

from pillow_heif import register_heif_opener


@functools.cache
def enable_heif() -> None:
    """注册 HEIF / HEIC 解码插件（只注册一次）。"""
    register_heif_opener()
