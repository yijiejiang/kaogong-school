"""纸卷照片预处理与题目裁剪。"""

from __future__ import annotations

import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

MAX_SIDE = 2000
JPEG_QUALITY = 85
MAX_PIXELS = 40_000_000
MAX_PHOTO_BYTES = 20 * 1024 * 1024
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}

try:  # iPhone 默认 HEIC，没有这个包就只能让用户转 JPEG
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:  # noqa: BLE001 - optional dependency
    logger.debug("pillow-heif is not installed; HEIC uploads will fail")


class PaperImageError(RuntimeError):
    """图片无法解析或格式不支持。"""


def prepare_image(
    source: Path,
    target: Path,
    max_side: int = MAX_SIDE,
) -> tuple[int, int]:
    """EXIF 校正 + 压缩成 JPEG，返回处理后的宽高。"""
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            image.thumbnail((max_side, max_side), Image.LANCZOS)
            target.parent.mkdir(parents=True, exist_ok=True)
            image.save(
                target,
                format="JPEG",
                quality=JPEG_QUALITY,
                optimize=True,
            )
            return image.width, image.height
    except Exception as exc:  # surface a readable error
        raise PaperImageError(f"图片无法读取：{exc}") from exc


def crop_question(
    source: Path,
    target: Path,
    bbox: list[float] | None,
    *,
    padding: float = 0.02,
) -> bool:
    """按归一化 bbox 裁剪题目；bbox 无效时裁整页。返回是否成功。"""
    try:
        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            width, height = image.size
            if not width or not height:
                return False
            if not bbox or len(bbox) != 4:
                left, top, right, bottom = 0, 0, width, height
            else:
                x1, y1, x2, y2 = (float(value) for value in bbox)
                x1, x2 = sorted((max(0.0, min(1.0, x1)), max(0.0, min(1.0, x2))))
                y1, y2 = sorted((max(0.0, min(1.0, y1)), max(0.0, min(1.0, y2))))
                if (x2 - x1) * (y2 - y1) < 0.005:
                    return False
                pad_x = (x2 - x1) * padding
                pad_y = (y2 - y1) * padding
                left = max(0, int((x1 - pad_x) * width))
                top = max(0, int((y1 - pad_y) * height))
                right = min(width, int((x2 + pad_x) * width))
                bottom = min(height, int((y2 + pad_y) * height))
            if right - left < 8 or bottom - top < 8:
                return False
            crop = image.crop((left, top, right, bottom))
            crop.thumbnail((1600, 1600), Image.LANCZOS)
            target.parent.mkdir(parents=True, exist_ok=True)
            crop.save(target, format="JPEG", quality=JPEG_QUALITY, optimize=True)
            return True
    except Exception:
        logger.warning("crop question failed", exc_info=True)
        return False


def crop_question_pages(
    regions: list[tuple[Path, list[float]]], target: Path
) -> bool:
    """裁下每页的有效区域，再按阅读顺序拼成一张原题图。"""
    if not regions:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as folder:
        output = Path(folder) / "question.jpg"
        if len(regions) == 1:
            source, bbox = regions[0]
            if not crop_question(source, output, bbox):
                return False
        else:
            crops = []
            for index, (source, bbox) in enumerate(regions):
                part = Path(folder) / f"{index}.jpg"
                if not crop_question(source, part, bbox, padding=0):
                    return False
                with Image.open(part) as image:
                    crops.append(image.convert("RGB"))
            gap = 12
            stitched = Image.new(
                "RGB",
                (max(crop.width for crop in crops),
                 sum(crop.height for crop in crops) + gap * (len(crops) - 1)),
                "white",
            )
            top = 0
            for crop in crops:
                stitched.paste(crop, (0, top))
                top += crop.height + gap
            stitched.save(output, format="JPEG", quality=JPEG_QUALITY, optimize=True)
        output.replace(target)
    return True


def validate_upload(filename: str, size: int) -> None:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in IMAGE_SUFFIXES:
        raise PaperImageError("只支持 JPG、PNG、WebP、HEIC 图片。")
    if size <= 0:
        raise PaperImageError("图片为空。")
    if size > MAX_PHOTO_BYTES:
        raise PaperImageError("单张图片不能超过 20 MB。")


def split_bands(
    source: Path,
    out_dir: Path,
    *,
    count: int = 3,
    overlap: float = 0.1,
) -> list[tuple[Path, float, float]]:
    """把长页面竖切成重叠条带，返回 (文件, 顶部比例, 高度比例)。"""
    bands: list[tuple[Path, float, float]] = []
    try:
        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            width, height = image.size
            if height <= 0:
                return []
            out_dir.mkdir(parents=True, exist_ok=True)
            step = 1.0 / count
            for index in range(count):
                top = max(0.0, index * step - overlap / 2)
                bottom = min(1.0, (index + 1) * step + overlap / 2)
                if bottom - top < 0.05:
                    continue
                crop = image.crop(
                    (0, int(top * height), width, int(bottom * height))
                )
                target = out_dir / f"band_{index + 1}.jpg"
                crop.save(target, format="JPEG", quality=JPEG_QUALITY, optimize=True)
                bands.append((target, top, bottom - top))
    except Exception:
        logger.warning("split paper bands failed", exc_info=True)
        return []
    return bands

