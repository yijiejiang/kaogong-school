"""Repair missing numbered conditions from the same PDF question, preserving its answer."""

import asyncio
import json
import re
import unicodedata
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Material, Question
from app.rag.ocr import recognize_image
from app.rag.page_images import render_pages
from app.services.deepseek_tools import DeepSeekConfig
from app.services.paper_set_pdf import original_pdf_path
from app.services.question_context import (
    SharedContext,
    context_gap,
    numbered_conditions,
    question_context_gap,
    question_number,
    store_context,
)
from app.services.question_extraction import split_questions
from app.services.question_identity import revise_question
from app.services.question_validation import check_question


class ContextRepairError(RuntimeError):
    pass


def _comparison(text: str) -> str:
    return re.sub(r"[^\w.%+\-]|_", "", unicodedata.normalize("NFKC", text))


def recover_numbered_conditions(question: Question, source: str) -> str:
    prefix = re.sub(r"^\s*\d{1,3}[.．、]\s*", "", question.stem)
    prefix = _comparison(prefix)[:20]
    if len(prefix) < 14:
        return ""
    try:
        options = json.loads(question.options_json)
    except (TypeError, ValueError):
        return ""
    if not isinstance(options, list) or len(options) < 2:
        return ""
    expected = [
        _comparison(str(option.get("text") or "")) for option in options if isinstance(option, dict)
    ]
    if len(expected) != len(options) or not all(expected):
        return ""
    target_number = question.question_no or question_number(question.stem)
    matches = set()
    for block in split_questions(source, limit=100):
        if target_number and question_number(block) != target_number:
            continue
        normalized = _comparison(block)
        if prefix not in normalized[:90] or not all(option in normalized for option in expected):
            continue
        conditions = numbered_conditions(block)
        if len(conditions) >= 2 and [number for number, _ in conditions] == list(
            range(1, len(conditions) + 1)
        ):
            matches.add("\n".join(f"（{number}）{text}" for number, text in conditions))
    return matches.pop() if len(matches) == 1 else ""


def _read_scope(
    path: Path, question: Question, deepseek: DeepSeekConfig | None
) -> SharedContext | None:
    page = question.source_page
    with pymupdf.open(path) as pdf:
        if not 1 <= page <= pdf.page_count:
            return None
        pages = list(range(max(1, page - 1), min(pdf.page_count, page + 1) + 1))
        text_layer = {number: pdf[number - 1].get_text(sort=True) for number in pages}

    with TemporaryDirectory(prefix="question-context-") as directory:
        recovered_pages = dict(text_layer)
        read_images: set[int] = set()
        for scope in ([page], pages):
            source = "\n".join(recovered_pages[number] for number in scope)
            if conditions := recover_numbered_conditions(question, source):
                return SharedContext(conditions, tuple(scope))
            to_read = [number for number in scope if number not in read_images]
            for frame in render_pages(path, to_read, Path(directory), dpi=180):
                result = recognize_image(frame.path, deepseek)
                recovered_pages[frame.page] = result.text or recovered_pages[frame.page]
                read_images.add(frame.page)
            if conditions := recover_numbered_conditions(
                question, "\n".join(recovered_pages[number] for number in scope)
            ):
                return SharedContext(conditions, tuple(scope))
    return None


async def repair_numbered_context(
    db: AsyncSession,
    question: Question,
    deepseek: DeepSeekConfig | None = None,
) -> Question:
    if (
        question.source != "material"
        or not question.source_page
        or not question_context_gap(question)
    ):
        raise ContextRepairError("这道题请直接从原卷复核。")
    material = await db.get(Material, question.material_id)
    path = original_pdf_path(material)
    if path is None:
        raise ContextRepairError("找不到原 PDF。")
    await db.commit()
    context = await asyncio.to_thread(_read_scope, path, question, deepseek)
    if not context:
        raise ContextRepairError("没能从对应原页核实完整条件，请查看原页或重新识别资料。")
    if reason := context_gap(question.stem, question.options_json, material_text=context.text):
        raise ContextRepairError(reason)
    revised = await revise_question(db, question)
    revised.context_id = await store_context(db, question.material_id, context)
    revised.context_review = ""
    ok, _ = check_question(
        qtype=question.type,
        stem=question.stem,
        options_json=question.options_json,
        answer_json=question.answer_json,
        rubric_json=question.rubric_json,
    )
    revised.quality_status = "approved" if ok else "needs_review"
    await db.commit()
    return revised
