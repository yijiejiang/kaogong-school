"""套卷识别：读目录、算印刷页→PDF 页偏移、生成 PaperSet。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR
from app.db.models import Material, PaperSet
from app.rag.ocr import ocr_image
from app.rag.page_images import render_pages
from app.schemas.settings import LlmSettings
from app.services.answer_key import (
    load_answer_map,
    match_answer_sections,
    normalize_title,
)
from app.services.settings_service import load_llm_settings
from app.services.vision import vision_json

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int], Awaitable[None]]
MAX_TOC_PAGES = 4
_HEADER_NOISE = re.compile(
    r"资料分析|海海刷|公众号|四海|公考|目录|答案|CONTENTS|第\s*\d+\s*页",
    re.IGNORECASE,
)


class PaperSetError(RuntimeError):
    pass


@dataclass
class DetectedSection:
    title: str
    printed_start_page: int


def _pdf_path(material: Material) -> Path:
    path = (DATA_DIR / material.file_path).resolve()
    if DATA_DIR.resolve() not in path.parents or not path.is_file():
        raise PaperSetError("原始 PDF 不存在，无法识别套卷。")
    return path


def _set_id(material_id: str, order_index: int) -> str:
    digest = hashlib.sha1(
        f"{material_id}|{order_index}".encode()
    ).hexdigest()[:16]
    return f"ps-{digest}"


async def _toc_sections(
    llm: LlmSettings,
    material: Material,
    pdf_path: Path,
) -> tuple[list[DetectedSection], int, str]:
    out_dir = UPLOAD_DIR / material.id / "paper_sets" / "toc"
    pages = list(range(1, min(MAX_TOC_PAGES, material.pdf_page_count) + 1))
    rendered = await asyncio.to_thread(
        render_pages, pdf_path, pages, out_dir
    )
    images = [item.path for item in rendered]
    if not images:
        raise PaperSetError("目录页渲染失败。")

    prompt = (
        "这是题本的前几页，其中可能包含目录。请提取目录里的所有章节标题"
        "和右侧对应的起始印刷页码，按目录顺序输出 JSON：\n"
        '{"toc_last_page":2,"entries":[{"title":"...","printed_page":1}]}\n'
        "规则：只提取目录条目，不要提取正文题目；页码取目录右侧的数字；"
        "如果这几页没有目录，entries 返回空数组。"
    )
    result = await vision_json(
        llm,
        system="你是考公题本目录识别助手，只输出 JSON。",
        prompt=prompt,
        image_paths=images,
        session_hint=f"paper-set-toc:{material.id}",
        max_tokens=4096,
    )
    payload = result.payload
    entries = payload.get("entries")
    sections: list[DetectedSection] = []
    if isinstance(entries, list):
        for item in entries:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            try:
                printed = int(item.get("printed_page") or 0)
            except (TypeError, ValueError):
                printed = 0
            if title and printed > 0:
                sections.append(DetectedSection(title, printed))
    if not sections:
        raise PaperSetError("目录里没有识别出章节。")
    try:
        toc_last = int(payload.get("toc_last_page") or 0)
    except (TypeError, ValueError):
        toc_last = 0
    if toc_last <= 0 or toc_last > len(images):
        toc_last = len(images)
    return sections, toc_last, result.model


async def _detect_offset(
    llm: LlmSettings,
    material: Material,
    pdf_path: Path,
    toc_last_page: int,
    sections: list[DetectedSection],
) -> int:
    pages = list(
        range(
            toc_last_page + 1,
            min(toc_last_page + 4, material.pdf_page_count) + 1,
        )
    )
    if not pages:
        raise PaperSetError("目录后没有正文页。")
    out_dir = UPLOAD_DIR / material.id / "paper_sets" / "offset"
    rendered = await asyncio.to_thread(
        render_pages, pdf_path, pages, out_dir
    )
    images = [item.path for item in rendered]
    if not images:
        raise PaperSetError("正文页渲染失败。")
    prompt = (
        "这是目录后的几页。请读出每页页脚的印刷页码和页面顶部的章节标题，"
        "按图片顺序输出 JSON：\n"
        '{"pages":[{"index":1,"printed_page":1,"heading":"..."}]}\n'
        "index 是第几张图片（从 1 开始）；读不到就填 0 或空字符串。"
    )
    result = await vision_json(
        llm,
        system="你是考公题本页码识别助手，只输出 JSON。",
        prompt=prompt,
        image_paths=images,
        session_hint=f"paper-set-offset:{material.id}",
        max_tokens=2048,
    )
    payload = result.payload
    first_title = normalize_title(sections[0].title)
    rows = payload.get("pages")
    candidates: list[tuple[int, int, str]] = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                index = int(row.get("index") or 0)
                printed = int(row.get("printed_page") or 0)
            except (TypeError, ValueError):
                continue
            heading = str(row.get("heading") or "")
            if 1 <= index <= len(images) and printed > 0:
                candidates.append((index, printed, heading))
    for index, printed, heading in candidates:
        if normalize_title(heading) == first_title:
            return pages[index - 1] - printed
    if candidates:
        index, printed, _ = candidates[0]
        return pages[index - 1] - printed

    # 兜底：第一段正文紧跟在目录后面
    return toc_last_page + 1 - min(
        section.printed_start_page for section in sections
    )


def _header_title(
    text: str,
    titles: list[str],
    current: str,
    current_index: int,
) -> tuple[str, int]:
    compact = re.sub(r"\s+", "", text or "")
    if current:
        normalized = normalize_title(current)
        if normalized and normalized in compact:
            return current, current_index
    matches: list[tuple[int, str]] = []
    for index, title in enumerate(titles):
        normalized = normalize_title(title)
        if normalized and normalized in compact:
            matches.append((index, title))
    if matches:
        nexts = [item for item in matches if item[0] > current_index]
        chosen = (
            min(nexts, key=lambda item: item[0])
            if nexts
            else max(matches, key=lambda item: item[0])
        )
        return chosen[1], chosen[0]
    # 有答案章节时只认已知标题，避免把正文行误当 running header
    if titles:
        return current, current_index
    candidates: list[tuple[int, int, str]] = []
    for line in (text or "").splitlines():
        line = line.strip().strip("｜|")
        if not line or len(line) > 30 or _HEADER_NOISE.search(line):
            continue
        if not re.search(r"[一-鿿]", line) or not re.search(r"\d", line):
            continue
        score = sum(
            1
            for keyword in ("套", "卷", "考点", "训练", "模拟", "刷题")
            if keyword in line
        )
        candidates.append((score, len(line), line))
    if candidates:
        return max(candidates)[2], current_index
    return current, current_index


async def _detect_by_headers(
    material: Material,
    pdf_path: Path,
    answer_titles: list[str],
    progress: ProgressCallback | None = None,
) -> list[DetectedSection]:
    """没有目录时按页眉 running header 分组；用答案章节标题做顺序消歧。"""
    pages = list(range(1, material.pdf_page_count + 1))
    out_dir = UPLOAD_DIR / material.id / "paper_sets" / "headers"
    rendered = await asyncio.to_thread(
        render_pages, pdf_path, pages, out_dir, 110
    )
    if not rendered:
        raise PaperSetError("页眉识别渲染失败。")
    sections: list[DetectedSection] = []
    current = ""
    current_index = -1
    for processed, item in enumerate(rendered, start=1):
        with Image.open(item.path) as image:
            width, height = image.size
            top = image.crop((0, 0, width, int(height * 0.11)))
        top_path = out_dir / f"top-{item.page:04d}.png"
        top.save(top_path)
        text, _ = await asyncio.to_thread(ocr_image, top_path)
        title, title_index = _header_title(
            text, answer_titles, current, current_index
        )
        if title and title != current:
            sections.append(DetectedSection(title, item.page))
            current, current_index = title, title_index
        if progress and processed % 20 == 0:
            await progress(processed, len(rendered))
    if not sections:
        raise PaperSetError("目录和页眉都没有识别出套卷。")
    return sections


def _build_ranges(
    sections: list[DetectedSection],
    offset: int,
    page_count: int,
) -> list[tuple[DetectedSection, int, int]]:
    ordered = sorted(sections, key=lambda item: item.printed_start_page)
    ranges: list[tuple[DetectedSection, int, int]] = []
    for index, section in enumerate(ordered):
        start = max(1, section.printed_start_page + offset)
        if index + 1 < len(ordered):
            next_start = max(1, ordered[index + 1].printed_start_page + offset)
            end = max(start, next_start - 1)
        else:
            end = page_count
        end = min(page_count, end)
        if start > page_count or end < start:
            continue
        ranges.append((section, start, end))
    return ranges


async def detect_paper_sets(
    db: AsyncSession,
    material: Material,
    llm: LlmSettings | None = None,
    progress: ProgressCallback | None = None,
) -> dict:
    """识别题本里的套卷并写入 PaperSet，返回统计。"""
    if not material.filename.lower().endswith(".pdf"):
        raise PaperSetError("只有 PDF 题本支持套卷识别。")
    llm = llm or await load_llm_settings(db)
    pdf_path = _pdf_path(material)
    if not material.pdf_page_count:
        import pymupdf

        document = pymupdf.open(pdf_path)
        material.pdf_page_count = document.page_count
        document.close()
    if progress:
        await progress(1, 4)
    answer_map = load_answer_map(material.answer_map_json)
    answer_titles = list(answer_map.keys())
    try:
        sections, toc_last, model = await _toc_sections(
            llm, material, pdf_path
        )
        if progress:
            await progress(2, 4)
        offset = await _detect_offset(
            llm, material, pdf_path, toc_last, sections
        )
    except Exception as exc:  # noqa: BLE001 - 没有目录/视觉不可用时回退页眉
        logger.warning(
            "paper set toc detection failed, fallback to headers: %s", exc
        )
        sections = await _detect_by_headers(
            material, pdf_path, answer_titles, progress
        )
        offset = 0
        model = "ocr-headers"
    if progress:
        await progress(3, 4)
    ranges = _build_ranges(sections, offset, material.pdf_page_count)
    if not ranges:
        raise PaperSetError("目录页范围换算失败。")

    answers = match_answer_sections(
        answer_map,
        [section.title for section, _, _ in ranges],
    )
    existing_rows = list(
        (
            await db.execute(
                select(PaperSet).where(PaperSet.material_id == material.id)
            )
        ).scalars()
    )
    existing = {row.order_index: row for row in existing_rows}
    kept_ids: set[str] = set()
    created = 0
    for order_index, (section, start, end) in enumerate(ranges):
        row = existing.get(order_index)
        if row is None:
            row = PaperSet(
                id=_set_id(material.id, order_index),
                material_id=material.id,
                order_index=order_index,
            )
            db.add(row)
            created += 1
        answer_map = answers.get(section.title, {})
        changed = (
            row.title != section.title
            or row.start_page != start
            or row.end_page != end
        )
        if changed and row.status in {"ready", "partial"}:
            row.status = "detected"
            row.question_count = 0
        row.title = section.title
        row.printed_start_page = section.printed_start_page
        row.start_page = start
        row.end_page = end
        row.answer_count = len(answer_map)
        row.expected_count = len(answer_map)
        row.answer_json = json.dumps(
            {str(number): letter for number, letter in sorted(answer_map.items())},
            ensure_ascii=False,
        )
        row.model = model
        row.error = ""
        kept_ids.add(row.id)

    # 删掉没有题目也没有试卷的旧套卷
    for row in existing_rows:
        if row.id in kept_ids:
            continue
        if not row.question_count and not row.exam_id:
            await db.delete(row)

    material.toc_json = json.dumps(
        [
            {"title": section.title, "printed_start_page": section.printed_start_page}
            for section, _, _ in ranges
        ],
        ensure_ascii=False,
    )
    material.page_offset = offset
    material.detection_status = "ready"
    material.detection_error = ""
    await db.commit()
    if progress:
        await progress(4, 4)
    return {
        "sections": len(ranges),
        "created": created,
        "offset": offset,
        "model": model,
    }
