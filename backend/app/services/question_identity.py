"""Question identity and references shared by the bank's write paths."""

import hashlib
import json
import re
import unicodedata
import uuid

from sqlalchemy import exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app.db.models import Answer, Chunk, ExamQuestion, Material, Question


def _normalized(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split())


def text_fingerprint(stem: str, options_json: str) -> str:
    """Compare complete stems and keyed option text, including punctuation and digits."""
    stem = re.sub(r"^\s*(?:\(\d+\)|\d+[．、]|\d+\.(?!\d))\s*", "", stem)
    try:
        options = json.loads(options_json)
    except (TypeError, ValueError):
        options = []
    keyed = (
        sorted(
            (str(item.get("key", "")).strip().upper(), _normalized(str(item.get("text", ""))))
            for item in options
            if isinstance(item, dict)
        )
        if isinstance(options, list)
        else []
    )
    content = json.dumps([_normalized(stem), keyed], ensure_ascii=False)
    return hashlib.sha256(content.encode()).hexdigest()


async def question_is_referenced(db: AsyncSession, question_id: str) -> bool:
    return bool(
        await db.scalar(
            select(
                or_(
                    exists().where(ExamQuestion.question_id == question_id),
                    exists().where(Answer.question_id == question_id),
                )
            )
        )
    )


def question_has_visuals(question: Question) -> bool:
    return bool(question.image_path or question.material_images_json not in ("", "[]", None))


def requires_question_image(stem: str, options_json: str) -> bool:
    try:
        options = json.loads(options_json)
    except (TypeError, ValueError):
        options = []
    return bool(
        re.search(
            r"如图|如下[图表]|下[图表]所示|[上下][图表]中|根据(?:上述|以下|所给)?(?:图表|[上下][图表]|表格|[图表][\d一二三])",
            stem,
        )
    ) or (
        isinstance(options, list)
        and any(
            isinstance(option, dict) and str(option.get("text") or "").strip() in {"", "见图"}
            for option in options
        )
    )


class QuestionRevisionConflict(RuntimeError):
    """Another request already retired this version."""


async def revise_question(db: AsyncSession, previous: Question) -> Question:
    values = {
        column.key: getattr(previous, column.key)
        for column in Question.__table__.columns
        if column.key not in {"id", "created_at"}
    }
    retired = await db.scalar(
        update(Question)
        .where(Question.id == previous.id, Question.quality_status != "archived")
        .values(quality_status="archived")
        .execution_options(synchronize_session=False)
        .returning(Question.id)
    )
    if retired is None:
        raise QuestionRevisionConflict("题目刚刚被更新，请刷新后重试。")
    set_committed_value(previous, "quality_status", "archived")
    replacement = Question(id=f"q-revision-{uuid.uuid4().hex}", **values)
    db.add(replacement)
    return replacement


async def backfill_question_pages(db: AsyncSession) -> int:
    """Recover the exact original chunk from the ID used by older PDF imports."""
    questions = (
        await db.scalars(
            select(Question)
            .join(Material, Question.material_id == Material.id)
            .where(
                Question.source == "material",
                Question.source_page == 0,
                Question.id.like("q-%"),
                Material.filename.ilike("%.pdf"),
            )
        )
    ).all()
    if not questions:
        return 0
    chunks_by_material: dict[str, list[Chunk]] = {}
    rows = await db.scalars(
        select(Chunk).where(
            Chunk.material_id.in_({row.material_id for row in questions}),
            Chunk.page > 0,
        )
    )
    for chunk in rows:
        chunks_by_material.setdefault(chunk.material_id, []).append(chunk)
    restored = 0
    for question in questions:
        if len(question.id) != 18:
            continue
        for chunk in chunks_by_material.get(question.material_id, []):
            old_key = f"{question.material_id}|{chunk.id}|{question.stem[:200]}"
            if question.id == f"q-{hashlib.sha1(old_key.encode()).hexdigest()[:16]}":
                question.source_page = chunk.page
                question.image_page_path = chunk.page_image_path
                restored += 1
                break
    if restored:
        await db.commit()
    return restored
