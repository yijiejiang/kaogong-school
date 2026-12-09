"""答案解析：把答案 PDF 解析成 {章节标题: {题号: 选项}}。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from pathlib import Path

import pymupdf

from app.schemas.settings import LlmSettings

logger = logging.getLogger(__name__)

_RANGE_RE = re.compile(
    r"^(\d+)\s*[-~—－]\s*(\d+)\s*([A-Da-d]+)$"
)
_SINGLE_RE = re.compile(r"^(\d+)\s*[.、．]\s*([A-Da-d]+)$")
_SKIP_RE = re.compile(
    r"关注|公众号|扫码|第\s*\d+\s*页|答案|解析|CONTENTS|目录", re.IGNORECASE
)
_HEADING_RE = re.compile(
    r"^[一-鿿A-Za-z0-9（）()第套卷模拟考点训练刷题\-—_ ]{1,40}$"
)


def normalize_title(text: str) -> str:
    """去掉空格、标点和全半角差异，方便「套题训练 1」和「套题训练1」匹配。"""
    value = unicodedata.normalize("NFKC", text or "").lower()
    value = re.sub(r"[\s　]+", "", value)
    value = re.sub(r"[·•.。、，,：:;；\-—_（）()【】\[\]《》<>/\\]+", "", value)
    value = value.replace("答案", "").replace("解析", "")
    return value


def _looks_like_heading(line: str) -> bool:
    if len(line) > 40 or _SKIP_RE.search(line):
        return False
    if not re.search(r"[一-鿿]", line):
        return False
    if not _HEADING_RE.match(line):
        return False
    # 纯中文或带章节编号的短行才算标题；避免把选项行/数字行当成标题
    return bool(re.search(r"\d", line) or len(line) <= 16)


def parse_answer_text(text: str) -> dict[str, dict[int, str]]:
    sections: dict[str, dict[int, str]] = {}
    current = ""
    for raw_line in (text or "").splitlines():
        line = unicodedata.normalize("NFKC", raw_line).strip()
        if not line:
            continue
        range_match = _RANGE_RE.match(line.replace(" ", ""))
        if range_match:
            start = int(range_match.group(1))
            letters = range_match.group(3).upper()
            if not current:
                current = "未命名章节"
            bucket = sections.setdefault(current, {})
            for offset, letter in enumerate(letters):
                bucket[start + offset] = letter
            continue
        single_match = _SINGLE_RE.match(line.replace(" ", ""))
        if single_match:
            if not current:
                current = "未命名章节"
            sections.setdefault(current, {})[
                int(single_match.group(1))
            ] = single_match.group(2).upper()
            continue
        if _looks_like_heading(line):
            current = line
    return sections


def parse_answer_pdf(path: Path) -> dict[str, dict[int, str]]:
    document = pymupdf.open(path)
    try:
        text = "\n".join(page.get_text() for page in document)
    finally:
        document.close()
    sections = parse_answer_text(text)
    logger.info("answer pdf parsed: %s sections", len(sections))
    return sections


async def parse_answer_pdf_vision(
    path: Path,
    llm: LlmSettings,
    out_dir: Path,
) -> dict[str, dict[int, str]]:
    """扫描版答案册：渲染页面交给多模态模型读章节+题号答案。"""
    from app.rag.page_images import render_pages
    from app.services.vision import vision_json

    document = pymupdf.open(path)
    page_count = document.page_count
    document.close()
    if page_count <= 0:
        return {}
    rendered = await asyncio.to_thread(
        render_pages, path, list(range(1, page_count + 1)), out_dir
    )
    if not rendered:
        return {}
    result = await vision_json(
        llm,
        system="你是考公答案册识别助手，只输出 JSON。",
        prompt=(
            "这是答案册。请按章节提取每道题的答案，只输出 JSON：\n"
            '{"sections":[{"title":"套题训练1","answers":{"1":"B","2":"C"}}]}\n'
            "规则：章节标题按答案册原文；答案只填 A/B/C/D，多选可填多个字母；"
            "题号用整数；没出现的题不要编造；不要输出解析。"
        ),
        image_paths=[item.path for item in rendered],
        session_hint=f"answer-vision:{path.stem}",
        max_tokens=8192,
    )
    raw_sections = result.payload.get("sections")
    sections: dict[str, dict[int, str]] = {}
    if isinstance(raw_sections, list):
        for item in raw_sections:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            answers = item.get("answers")
            if not title or not isinstance(answers, dict):
                continue
            bucket: dict[int, str] = {}
            for number, letter in answers.items():
                if not str(number).isdigit():
                    continue
                value = re.sub(r"[^A-D]", "", str(letter).upper())
                if value:
                    bucket[int(number)] = value
            if bucket:
                sections[title] = bucket
    logger.info("answer pdf parsed by vision: %s sections", len(sections))
    return sections


def dump_answer_map(sections: dict[str, dict[int, str]]) -> str:
    return json.dumps(
        {
            title: {str(number): letter for number, letter in sorted(items.items())}
            for title, items in sections.items()
        },
        ensure_ascii=False,
    )


def load_answer_map(raw: str) -> dict[str, dict[int, str]]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    result: dict[str, dict[int, str]] = {}
    for title, items in data.items():
        if not isinstance(items, dict):
            continue
        result[title] = {
            int(number): str(letter).upper()
            for number, letter in items.items()
            if str(number).isdigit()
        }
    return result


def load_set_answers(raw: str) -> dict[int, str]:
    """PaperSet.answer_json 是扁平的 {题号: 选项}。"""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        int(number): str(letter).upper()
        for number, letter in data.items()
        if str(number).isdigit()
    }


def match_answer_sections(
    answer_map: dict[str, dict[int, str]],
    set_titles: list[str],
) -> dict[str, dict[int, str]]:
    """把答案章节尽量对到检测出的套卷标题上。"""
    normalized = {
        normalize_title(title): title for title in answer_map if title
    }
    matched: dict[str, dict[int, str]] = {}
    used: set[str] = set()
    unmatched_titles: list[str] = []
    for title in set_titles:
        key = normalize_title(title)
        answer_title = normalized.get(key)
        if answer_title is None:
            for candidate_key, candidate_title in normalized.items():
                if not candidate_key or candidate_key in used:
                    continue
                if candidate_key in key or key in candidate_key:
                    answer_title = candidate_title
                    break
        if answer_title is None:
            unmatched_titles.append(title)
            continue
        used.add(answer_title)
        matched[title] = answer_map.get(answer_title, {})

    remaining_answers = [
        title for title in answer_map if title not in used
    ]
    if len(unmatched_titles) == len(remaining_answers):
        for title, answer_title in zip(unmatched_titles, remaining_answers):
            matched[title] = answer_map.get(answer_title, {})
    return matched
