"""Extract source-backed answer keys from combined question and explanation PDFs."""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Material, MaterialPdfPage
from app.rag.ocr import ocr_image
from app.rag.page_images import render_pages
from app.schemas.settings import LlmSettings
from app.services.answer_key import normalize_answer_letters
from app.services.deepseek_tools import ocr_file, resolve_config
from app.services.vision import vision_configured, vision_json

logger = logging.getLogger(__name__)

ANSWER_SECTION = re.compile(r"^(?:参考答案(?:及解析)?|答案(?:与|及)?解析|标准答案|答案速查|答案)\s*[：:]?$")
_NUMBERED = re.compile(r"^\s*(?:第\s*(\d{1,3})\s*题\s*[.、:]?|(?P<no>\d{1,3})[.、](?!\d))\s*")
_MARKER = re.compile(
    r"(?:【\s*(?:参考|正确|标准)?答案\s*】|(?:参考|正确|标准)?答案\s*[:：]|"
    r"【\s*正确选项\s*】|正确选项\s*[:：]|(?:正确)?答案(?:为|是))\s*[:：]?\s*"
    r"([A-Da-d](?:[、, /]*[A-Da-d]){0,3})(?![a-zA-Z0-9])"
)
_EXPLANATION = re.compile(r"(?:【\s*(?:题目)?解析\s*】|(?:题目)?解析\s*[:：])\s*")
_KEY_PAIR = re.compile(r"(?<!\S)(\d{1,3})[.、:)]\s*([A-Da-d]{1,4})(?=\s|$)")
_KEY_RANGE = re.compile(r"^(\d{1,3})\s*[-~—]\s*(\d{1,3})\s*[:.]?\s*([A-Da-d ]+)$")
_OPTION = re.compile(r"(?<![a-zA-Z])([A-D])[.、:]\s*\S")


@dataclass
class AnswerEvidence:
    value: str
    page: int
    explanation_page: int | None = None


@dataclass
class EmbeddedAnswers:
    candidates: dict[int, dict[str, AnswerEvidence]] = field(default_factory=dict)
    question_pages: dict[int, set[int]] = field(default_factory=dict)
    expected_count: int = 0

    def add(self, number: int, value: str, page: int) -> AnswerEvidence | None:
        if not number or not value:
            return None
        values = self.candidates.setdefault(number, {})
        return values.setdefault(value, AnswerEvidence(value, page))

    @property
    def known_numbers(self) -> set[int]:
        numbers = set(self.question_pages) | set(self.candidates)
        if self.expected_count and (not numbers or max(numbers) <= self.expected_count):
            numbers.update(range(1, self.expected_count + 1))
        return numbers


def _read_native(path: Path, cached: dict[int, str]) -> dict[int, str]:
    with pymupdf.open(path) as pdf:
        return {
            number: cached[number] if number in cached else pdf[number - 1].get_text(sort=True)
            for number in range(1, pdf.page_count + 1)
        }


async def answer_page_texts(
    db: AsyncSession, material: Material, path: Path,
) -> tuple[dict[int, str], dict[int, str]]:
    saved = (await db.scalars(select(MaterialPdfPage).where(
        MaterialPdfPage.material_id == material.id
    ))).all()
    native_cache = {row.page: row.native_text for row in saved if row.status != "failed"}
    sources = await asyncio.to_thread(_read_native, path, native_cache)
    recognized = {
        row.page: row.recognized_text for row in saved
        if row.recognized_text and row.status in {"ready", "partial", "truncated"}
    }
    return sources, recognized


def parse_embedded_pages(pages: list[tuple[int, str]], *, answer_section: bool = False) -> EmbeddedAnswers:
    result = EmbeddedAnswers()
    number = 0
    options: set[str] = set()
    question_page = 0
    last_answer: AnswerEvidence | None = None
    for page, text in pages:
        for raw in text.splitlines():
            line = unicodedata.normalize("NFKC", raw).strip()
            if not line:
                continue
            if count := re.search(r"(?:共计?|总计|共设)\s*(\d{1,3})\s*道?题", line):
                result.expected_count = max(result.expected_count, int(count[1]))
            if ANSWER_SECTION.fullmatch(line):
                answer_section = True
                continue
            if answer_section:
                if span := _KEY_RANGE.fullmatch(line):
                    first, last = int(span[1]), int(span[2])
                    letters = span[3].replace(" ", "").upper()
                    if last - first + 1 == len(letters):
                        for offset, value in enumerate(letters):
                            result.add(first + offset, value, page)
                        continue
                pairs = list(_KEY_PAIR.finditer(line))
                if pairs and not _KEY_PAIR.sub("", line).strip():
                    for pair in pairs:
                        last_answer = result.add(int(pair[1]), normalize_answer_letters(pair[2]), page)
                    continue
            if heading := _NUMBERED.match(line):
                number = int(heading[1] or heading["no"])
                question_page = page
                options = set()
                last_answer = None
                line = line[heading.end():]
            if number and (marker := _MARKER.search(line)):
                last_answer = result.add(number, normalize_answer_letters(marker[1]), page)
            elif (
                number and (explanation := _EXPLANATION.search(line))
                and (value := normalize_answer_letters(line[:explanation.start()].strip(" .。:")))
            ):
                last_answer = result.add(number, value, page)
            if last_answer and (explanation := _EXPLANATION.search(line)):
                last_answer.explanation_page = page
                line = line[:explanation.start()]
            if number and not answer_section:
                options.update(_OPTION.findall(line))
                if len(options) >= 3:
                    result.question_pages.setdefault(number, set()).add(question_page)
    return result


def combine_answer_readings(target: EmbeddedAnswers, other: EmbeddedAnswers) -> None:
    target.expected_count = max(target.expected_count, other.expected_count)
    for number, pages in other.question_pages.items():
        target.question_pages.setdefault(number, set()).update(pages)
    for number, values in other.candidates.items():
        for value, item in values.items():
            existing = target.add(number, value, item.page)
            if existing and not existing.explanation_page:
                existing.explanation_page = item.explanation_page


async def reread_embedded_pages(
    path: Path, pages: list[int], llm: LlmSettings, *, pdf_mode: str, ocr_engine: str,
) -> dict[int, str]:
    config = resolve_config(llm)
    result = {}
    with tempfile.TemporaryDirectory(prefix="paper-answers-") as temp:
        for page in pages:
            try:
                images = await asyncio.to_thread(render_pages, path, [page], Path(temp), 160)
                if not images:
                    continue
                image = images[0].path
                text, _ = await asyncio.to_thread(ocr_image, image)
                result[page] = text
                if parse_embedded_pages([(page, text)]).candidates or (
                    pdf_mode == "ocr" and ocr_engine == "local"
                ):
                    continue
                if config.ready and pdf_mode != "vision":
                    recognized = await ocr_file(config, image, purpose="text_recognition")
                    if not any(item.truncated for item in recognized):
                        result[page] = "\n".join(item.text for item in recognized)
                elif pdf_mode != "ocr" and vision_configured(llm):
                    read = await vision_json(
                        llm,
                        system="你只负责逐字转录图片，不解题，不推断答案。",
                        prompt='转录这一页，保留原题号、答案标记、解析标记和换行。输出 JSON {"text":"原文"}。',
                        image_paths=[image],
                    )
                    if not read.truncated and isinstance(read.payload.get("text"), str):
                        result[page] = read.payload["text"]
            except Exception as exc:  # noqa: BLE001 - each failed page is left for review
                logger.warning("Embedded answer page %s could not be reread: %s", page, type(exc).__name__)
    return result
