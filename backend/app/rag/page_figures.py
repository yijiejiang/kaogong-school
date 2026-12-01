"""从文字版 PDF 里抽出真正是图形的内嵌图片。

扫描页的整页图、页眉 logo、水印都不是要展示的图：按像素尺寸、面积占比
和跨页重复次数过滤，只留下像题图/图表的图片。矢量图形不在这里处理，
资料库会退回显示整页原图。
"""

from __future__ import annotations

import hashlib
import logging
import shutil
from pathlib import Path

import pymupdf

logger = logging.getLogger(__name__)

MIN_IMAGE_SIDE = 120  # 像素；太小的是图标/装饰
MIN_AREA_RATIO = 0.015  # 小于页面 1.5% 的当装饰
MAX_AREA_RATIO = 0.85  # 几乎铺满整页的是扫描页/背景图
MAX_FIGURES = 200
REPEAT_RATIO = 0.5  # 半数以上页面都出现的按 logo/水印处理
# 同一张图在超过这么多页重复出现，按水印/页眉装饰处理（不同页可能是不同 xref）
MAX_SAME_IMAGE_PAGES = 2


def extract_figures(pdf_path: Path, out_dir: Path) -> dict[int, list[str]]:
    """返回 {页码: [图片文件名]}，图片写到 out_dir。"""
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    document = pymupdf.open(pdf_path)
    try:
        pages = list(document)
        if not pages:
            return {}

        counts: dict[int, int] = {}
        for page in pages:
            seen: set[int] = set()
            for item in page.get_images(full=True):
                xref = int(item[0])
                if xref in seen:
                    continue
                seen.add(xref)
                counts[xref] = counts.get(xref, 0) + 1

        candidates: list[tuple[int, int, str]] = []
        image_pages: dict[str, set[int]] = {}
        for page_index, page in enumerate(pages, start=1):
            page_area = abs(page.rect.width * page.rect.height) or 1.0
            seen = set()
            for item in page.get_images(full=True):
                xref = int(item[0])
                if xref in seen:
                    continue
                seen.add(xref)

                width, height = int(item[2] or 0), int(item[3] or 0)
                if width < MIN_IMAGE_SIDE or height < MIN_IMAGE_SIDE:
                    continue
                rects = page.get_image_rects(xref)
                if not rects:
                    continue
                rect = rects[0]
                area_ratio = abs(rect.width * rect.height) / page_area
                if area_ratio < MIN_AREA_RATIO or area_ratio > MAX_AREA_RATIO:
                    continue
                if (
                    len(pages) >= 5
                    and counts.get(xref, 0) / len(pages) > REPEAT_RATIO
                ):
                    continue

                try:
                    raw = document.extract_image(xref).get("image") or b""
                except Exception:
                    logger.warning(
                        "hash figure xref %s failed", xref, exc_info=True
                    )
                    continue
                digest = (
                    hashlib.sha1(raw).hexdigest() if raw else f"xref:{xref}"
                )
                candidates.append((page_index, xref, digest))
                image_pages.setdefault(digest, set()).add(page_index)

        result: dict[int, list[str]] = {}
        page_counts: dict[int, int] = {}
        saved = 0
        for page_index, xref, digest in candidates:
            if saved >= MAX_FIGURES:
                break
            if len(image_pages[digest]) > MAX_SAME_IMAGE_PAGES:
                continue
            number = page_counts.get(page_index, 0) + 1
            name = f"p{page_index:04d}_{number:02d}.png"
            target = out_dir / name
            try:
                pixmap = pymupdf.Pixmap(document, xref)
                if (
                    pixmap.colorspace is None
                    or pixmap.colorspace.n > 3
                    or pixmap.alpha
                ):
                    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
                pixmap.save(target)
            except Exception:
                logger.warning(
                    "extract figure xref %s failed", xref, exc_info=True
                )
                target.unlink(missing_ok=True)
                continue
            result.setdefault(page_index, []).append(name)
            page_counts[page_index] = number
            saved += 1
        return result
    finally:
        document.close()
