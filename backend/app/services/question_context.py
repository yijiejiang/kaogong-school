"""Resolve material dependencies and keep the original pages available for review."""

import hashlib
import json
import re
from bisect import bisect_right
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Chunk, PaperSet, Question, QuestionContext
from app.services.question_identity import question_has_visuals, requires_question_image

_QUESTION_NO = re.compile(r"^[ \t]*(\d{1,3})[.．、](?!\d)[ \t]*", re.MULTILINE)
_CONDITION = re.compile(r"(?:[（(]\s*([1-9]\d?)\s*[）)]|([①②③④⑤⑥⑦⑧⑨⑩]))[ \t]*")
_INTRO = re.compile(
    r"据了解[：:]|已知如下|如下条件|满足(?:了)?以下条件|以下条件[：:]|有以下(?:几个|[一二三四五六七八九十\d]+个)(?:判断|条件|陈述)[：:]"
)
_DEPENDENT_PROMPT = re.compile(
    r"^(?:问题[：:]\s*)?(?:请)?(?:根据|依据|由|结合|阅读)?(?:上述|上面|以上|上文|给定|所给|下列|以下)"
    r"(?:材料|资料|数据|信息|文段|文字)|^针对(?:材料|资料)反映"
)
_REFERENCE = re.compile(r"(?:上述|上面|以上|上文|给定|所给)(?:材料|资料|数据|文段|文字)")
_TABLE_PROMPT = re.compile(r"(?:^|问题[：:]\s*)(?:根据)?(?:表中|图中)")
_NO_CONDITIONS = re.compile(r"^(?:根据|依据|由|结合|请问|下列|以下|据此|问[：:])")
_RANGE = re.compile(
    r"^[^\n]{0,75}(?:资料|材料)[^\n]{0,35}(?:回答|作答)[^\n\d]{0,15}"
    r"(\d{1,3})\s*[—–～~至-]+\s*(\d{1,3})\s*题[^\n]*(?:\n|$)",
    re.MULTILINE,
)
_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"


@dataclass(frozen=True)
class SharedContext:
    text: str
    pages: tuple[int, ...] = ()


def question_number(text: str) -> int | None:
    match = _QUESTION_NO.match(text)
    return int(match[1]) if match else None


def numbered_conditions(text: str) -> list[tuple[int, str]]:
    lead = _INTRO.search(text)
    if not lead:
        return []
    tail = text[lead.end() :]
    markers = list(_CONDITION.finditer(tail))
    conditions = []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(tail)
        condition = re.split(
            r"\n[ \t]*(?:根据|请问|下列|以下|据此|问[：:]|[A-DＡ-Ｄ][.．、])",
            tail[marker.end() : end],
            1,
        )[0]
        condition = condition.strip(" \r\n\t；;。")
        if condition:
            conditions.append(
                (int(marker[1]) if marker[1] else _CIRCLED.index(marker[2]) + 1, condition)
            )
    return conditions


def context_gap(
    stem: str, options_json: str, *, material_text: str = "", has_visuals: bool = False
) -> str:
    lead = _INTRO.search(stem)
    if lead:
        trail = stem[lead.end() :].strip(" \r\n\t：:，,。")
        conditions = numbered_conditions(stem)
        missing = not conditions and (not trail or _NO_CONDITIONS.match(trail))
        numbered = [number for number, _ in conditions]
        if not material_text and (
            missing or (numbered and numbered != list(range(1, numbered[-1] + 1)))
        ):
            return "缺少题干列出的作答条件"
    own_stem = _QUESTION_NO.sub("", stem, count=1).lstrip()
    if not (material_text or has_visuals) and (
        _DEPENDENT_PROMPT.match(own_stem) or (len(own_stem) < 65 and _REFERENCE.search(own_stem))
    ):
        return "缺少题目引用的共用材料"
    if not has_visuals and (
        requires_question_image(stem, options_json) or _TABLE_PROMPT.search(stem)
    ):
        return "缺少作答所需的原图或表格"
    return ""


def question_context_gap(question: Question) -> str:
    return question.context_review or context_gap(
        question.stem,
        question.options_json,
        material_text=question.context_id,
        has_visuals=question_has_visuals(question),
    )


def shared_contexts(chunks: list[Chunk]) -> dict[int, SharedContext]:
    parts: list[str] = []
    offsets: list[int] = []
    length = 0
    for chunk in chunks:
        offsets.append(length)
        parts.append(chunk.content)
        length += len(chunk.content) + 1
    source = "\n".join(parts)
    result: dict[int, SharedContext] = {}
    ambiguous: set[int] = set()
    ranges = list(_RANGE.finditer(source))
    for index, heading in enumerate(ranges):
        first, last = int(heading[1]), int(heading[2])
        if not 1 <= first <= last <= first + 20:
            continue
        stop = ranges[index + 1].start() if index + 1 < len(ranges) else len(source)
        if (
            not (marker := _QUESTION_NO.search(source, heading.end(), stop))
            or int(marker[1]) != first
        ):
            continue
        text = source[heading.end() : marker.start()].strip()
        if len(text) < 12:
            continue
        start_index = max(0, bisect_right(offsets, heading.end()) - 1)
        end_index = max(0, bisect_right(offsets, marker.start() - 1) - 1)
        pages = tuple(
            sorted({chunk.page for chunk in chunks[start_index : end_index + 1] if chunk.page})
        )
        context = SharedContext(text, pages)
        for number in range(first, last + 1):
            if number in result:
                ambiguous.add(number)
            result[number] = context
    return {number: context for number, context in result.items() if number not in ambiguous}


def page_numbers(raw: str) -> list[int]:
    try:
        pages = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return (
        [page for page in pages if type(page) is int and page > 0]
        if isinstance(pages, list)
        else []
    )


def question_pages(question: Question, context: QuestionContext | None = None) -> list[int]:
    pages = page_numbers(question.source_pages_json)
    if question.source_page > 0:
        pages.append(question.source_page)
    if context:
        pages.extend(page_numbers(context.pages_json))
    return sorted(set(pages))


def context_payload(question: Question, contexts: dict[str, QuestionContext]) -> dict:
    context = contexts.get(question.context_id)
    return {
        "context_text": context.text if context else "",
        "context_review": question_context_gap(question)
        if question.source != "paper_set_original"
        else "",
        "source_pages": question_pages(question, context),
        "material_id": question.material_id,
    }


async def load_question_contexts(
    db: AsyncSession, questions: list[Question]
) -> dict[str, QuestionContext]:
    ids = {q.context_id for q in questions if q.context_id}
    if not ids:
        return {}
    rows = await db.scalars(select(QuestionContext).where(QuestionContext.id.in_(ids)))
    return {row.id: row for row in rows}


async def store_context(db: AsyncSession, material_id: str, context: SharedContext) -> str:
    values = {
        "material_id": material_id,
        "text": context.text,
        "pages_json": json.dumps(context.pages),
    }
    key = hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    await db.execute(insert(QuestionContext).values(id=key, **values).on_conflict_do_nothing())
    return key


async def audit_existing_contexts(db: AsyncSession) -> int:
    """Keep incomplete older imports reviewable without removing their exam links."""
    rows = list(
        await db.scalars(
            select(Question).where(
                Question.source.in_(["material", "vision", "paper_set", "seed"]),
                Question.quality_status.in_(["approved", "needs_review"]),
            )
        )
    )
    set_ids = {
        q.paper_set_id for q in rows if q.paper_set_id and q.quality_status == "needs_review"
    }
    paper_sets = (
        {
            paper.id: paper
            for paper in await db.scalars(select(PaperSet).where(PaperSet.id.in_(set_ids)))
        }
        if set_ids
        else {}
    )
    raw_sets = {}
    for paper in paper_sets.values():
        try:
            raw_sets[paper.id] = json.loads(paper.raw_json or "{}")
        except ValueError:
            continue
    changed = 0
    for question in rows:
        reason = question_context_gap(question)
        before = (question.context_review, question.quality_status, question.source_pages_json)
        paper = paper_sets.get(question.paper_set_id)
        raw = raw_sets.get(question.paper_set_id)
        if paper and isinstance(raw, dict) and question.quality_status == "needs_review":
            by_no = raw.get("verification_errors") or {}
            reason = reason or (
                by_no.get(str(question.question_no), "") if isinstance(by_no, dict) else ""
            )
            if reason and not question_pages(question):
                pages = _paper_candidate_pages(raw, question.question_no)
                question.source_pages_json = json.dumps(
                    [page for page in pages if paper.start_page <= page <= paper.end_page]
                )
        if reason:
            question.context_review = reason
            question.quality_status = "needs_review"
        if before != (question.context_review, question.quality_status, question.source_pages_json):
            changed += 1
    if changed:
        await db.commit()
    return changed


def _paper_candidate_pages(raw: dict, number: int) -> list[int]:
    item = next(
        (
            candidate
            for candidate in raw.get("questions") or []
            if isinstance(candidate, dict) and candidate.get("no") == number
        ),
        {},
    )
    regions = list(item.get("regions") or [])
    group, materials = item.get("material_group"), raw.get("materials") or []
    shared = item.get("relocated_material") or []
    if (
        not shared
        and type(group) is int
        and 0 <= group < len(materials)
        and isinstance(materials[group], dict)
    ):
        shared = materials[group].get("regions") or []
    return sorted(
        {
            region["pdf_page"]
            for region in [*regions, *shared]
            if isinstance(region, dict) and type(region.get("pdf_page")) is int
        }
    )
