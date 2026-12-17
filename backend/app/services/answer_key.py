"""答案解析：把答案 PDF 解析成 {章节标题: {题号: 选项}}。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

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
    *,
    progress: Callable[[int, int], Awaitable[None]] | None = None,
) -> dict[str, dict[int, str]]:
    """Read a scanned answer booklet in small, ordered image batches."""
    from app.services.vision import VisionError, VisionPayloadTooLarge, vision_json

    with pymupdf.open(path) as document:
        page_count = document.page_count

    sections: dict[str, dict[int, set[str]]] = {}
    locations: list[tuple[str, int, list[int]]] = []
    current = ""
    carried_question: int | None = None
    out_dir.mkdir(parents=True, exist_ok=True)

    async def read_batch(numbers: list[int], max_edge: int = 2100) -> None:
        nonlocal current, carried_question
        images = await asyncio.to_thread(_answer_images, path, numbers, out_dir, max_edge)
        try:
            # Base64 adds about a third to the raw image size.
            if sum(item.stat().st_size for item in images) > 8 * 1024 * 1024:
                raise VisionPayloadTooLarge("答案页图片过大。")
            result = await vision_json(
                llm,
                system="你是考公答案册转录工具。只输出 JSON。",
                prompt=(
                    '按顺序转录这几页的答案，格式 {"sections":[{"title":"套卷名",'
                    '"page":3,"answers":{"1":"B","2":"AC"}}],"last_question_no":2}。'
                    '只绑定正文明确印刷的题号和参考答案。忽略旁栏批注的圈号、页码和选项编号。'
                    '按图片分别输出，page 填参考答案所在图片的 PDF 页码，同一章节跨页时分条输出。'
                    '页首只有续页答案时，题号来自前页正文。无法核对时跳过，不猜题号。'
                    'last_question_no 填本批次最后一个正文题号，即使它的答案还在下一页。'
                    '遇到新的章节标题用原文；页首是上批次的续页则 title 留空。'
                    f"上一批结束时的章节是 {current or '未知'}，正文题号为 {carried_question or '未知'}。"
                ),
                image_paths=images,
                image_labels=[f"答案 PDF 第 {number} 页" for number in numbers],
                session_hint=f"answer-vision:{path.stem}",
                max_tokens=4096,
            )
            if result.truncated:
                raise VisionPayloadTooLarge("答案识别输出被截断。")
        except VisionPayloadTooLarge:
            if len(numbers) > 1:
                middle = len(numbers) // 2
                await read_batch(numbers[:middle], max_edge)
                await read_batch(numbers[middle:], max_edge)
            elif max_edge > 1200:
                await read_batch(numbers, 1200)
            else:
                raise VisionError(f"答案 PDF 第 {numbers[0]} 页仍无法完整识别。") from None
            return

        last_question = result.payload.get("last_question_no")
        carried_question = last_question if type(last_question) is int and 1 <= last_question <= 999 else None
        raw_sections = result.payload.get("sections")
        if not isinstance(raw_sections, list):
            raise VisionError(f"答案 PDF 第 {numbers[0]} 页的识别结果缺少章节字段。")
        for item in raw_sections:
            if not isinstance(item, dict) or not isinstance(item.get("answers"), dict):
                continue
            title = str(item.get("title") or "").strip()
            if title:
                current = next((key for key in sections if normalize_title(key) == normalize_title(title)), title)
            current = current or "未命名章节"
            bucket = sections.setdefault(current, {})
            page = item.get("page", numbers[0])
            if type(page) is int and page in numbers:
                locations.append((current, page, [
                    int(number) for number in item["answers"] if str(number).isdigit()
                ]))
            for number, letter in item["answers"].items():
                value = normalize_answer_letters(letter)
                if str(number).isdigit() and int(number) > 0 and value:
                    bucket.setdefault(int(number), set()).add(value)

    for first in range(1, page_count + 1, 3):
        numbers = list(range(first, min(first + 3, page_count + 1)))
        await read_batch(numbers)
        if progress:
            await progress(numbers[-1], page_count)
    if locations:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as cache:
            json.dump(locations, cache, ensure_ascii=False)
        Path(cache.name).replace(path.with_suffix(".locations.json"))
    return {
        title: {number: next(iter(values)) for number, values in answers.items() if len(values) == 1}
        for title, answers in sections.items()
        if any(len(values) == 1 for values in answers.values())
    }


def normalize_answer_letters(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value).upper().strip()
    if not re.fullmatch(r"[A-D](?:[、, /]*[A-D]){0,3}", text):
        return ""
    return "".join(sorted(set(re.findall(r"[A-D]", text))))


def _answer_images(path: Path, numbers: list[int], out_dir: Path, max_edge: int) -> list[Path]:
    with pymupdf.open(path) as document:
        images = []
        for number in numbers:
            page = document[number - 1]
            zoom = min(3.0, max_edge / max(page.rect.width, page.rect.height))
            target = out_dir / f"answer-{number:04d}-{max_edge}.jpg"
            page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(target, jpg_quality=84)
            images.append(target)
        return images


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


def _numbered_practice_key(title: str) -> str:
    key = normalize_title(title)
    match = re.fullmatch(r"练习题第?([0-9]+)套?", key)
    return f"练习题{match[1]}" if match else key


def exclude_unconfirmed_trailing_answer(
    answers: dict[int, str], source_numbers: set[int] | None = None,
) -> dict[int, str]:
    """A lone OCR number after a long gap cannot establish a suite's size."""
    if len(answers) < 6:
        return answers
    *prefix, last = sorted(answers)
    if source_numbers and max(source_numbers) >= last:
        return answers
    # Allow a few genuinely missing answers inside the main sequence.
    dense_prefix = prefix[0] == 1 and len(prefix) / prefix[-1] >= 0.8
    if dense_prefix and last - prefix[-1] >= 4:
        return {number: answers[number] for number in prefix}
    return answers


def missing_answer_numbers(answers: dict[int, str]) -> set[int]:
    # An internal gap in a key starting at 1 should not disappear from the exam.
    if not answers or min(answers) != 1 or max(answers) > 999:
        return set()
    return set(range(1, max(answers))) - answers.keys()


def match_answer_sections(
    answer_map: dict[str, dict[int, str]],
    set_titles: list[str],
) -> dict[str, dict[int, str]]:
    """Match only unambiguous section identities before using a key for grading."""
    if len(set_titles) == len(answer_map) == 1 and "未命名章节" in answer_map:
        return {set_titles[0]: answer_map["未命名章节"]}
    normalized: dict[str, list[dict[int, str]]] = {}
    for title, answers in answer_map.items():
        key = _numbered_practice_key(title)
        if key:
            normalized.setdefault(key, []).append(answers)
    result = {}
    keys = [_numbered_practice_key(title) for title in set_titles]
    for title, key in zip(set_titles, keys, strict=True):
        matches = normalized.get(key, [])
        if keys.count(key) != 1 or not matches:
            continue
        if len(matches) == 1:
            result[title] = matches[0]
        elif re.fullmatch(r"练习题[0-9]+", key):
            candidates: dict[int, set[str]] = {}
            for answers in matches:
                for number, value in answers.items():
                    candidates.setdefault(number, set()).add(value)
            result[title] = {
                number: next(iter(values)) for number, values in candidates.items()
                if len(values) == 1
            }
    return result


def find_answer_pdf_page(
    path: Path, title: str, section_titles: list[str], question_no: int | None,
) -> int | None:
    """Return a page in the answer booklet from its own headings or answer records."""
    key = _numbered_practice_key(title)
    known = {_numbered_practice_key(item) for item in section_titles}
    cache = path.with_suffix(".locations.json")
    entries: list[tuple[str, int, list[int]]] = []
    if cache.is_file():
        entries = json.loads(cache.read_text(encoding="utf-8"))
    else:
        current = key if len(known) == 1 else ""
        from app.rag.ocr import ocr_image

        with pymupdf.open(path) as pdf, TemporaryDirectory() as temp:
            image = Path(temp) / "answer-page.png"
            for page, document_page in enumerate(pdf, 1):
                numbers: list[int] = []
                text = document_page.get_text(sort=True)
                if not text.strip() and document_page.get_images():
                    document_page.get_pixmap(dpi=120, alpha=False).save(image)
                    text, _ = ocr_image(image)
                for line in text.splitlines():
                    heading = _numbered_practice_key(line)
                    if heading in known:
                        if current and numbers:
                            entries.append((current, page, numbers))
                        current, numbers = heading, []
                        entries.append((current, page, []))
                    elif current and (match := re.match(r"^\s*(\d{1,3})[.．、](?!\d)", line)):
                        numbers.append(int(match[1]))
                if current and numbers:
                    entries.append((current, page, numbers))
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
            json.dump(entries, output, ensure_ascii=False)
        Path(output.name).replace(cache)
    section = [
        (page, numbers) for name, page, numbers in entries
        if _numbered_practice_key(name) == key or (len(known) == 1 and name == "未命名章节")
    ]
    if not section:
        return None
    if question_no is not None:
        candidates = [
            (abs(question_no - number), number > question_no, page)
            for page, numbers in section for number in numbers
        ]
        if candidates:
            return min(candidates)[2]
    return min(page for page, _ in section)
