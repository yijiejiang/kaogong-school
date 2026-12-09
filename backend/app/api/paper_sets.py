"""套卷识别结果、按套解析和按套出卷。"""

import json
import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Material, PaperSet, Question
from app.db.session import get_db
from app.exams.service import ExamError, exam_summary, generate_exam_from_set
from app.schemas.exams import ExamOut
from app.schemas.materials import JobOut
from app.schemas.paper_sets import (
    ExamFromSetRequest,
    PaperSetAnswerUpdate,
    PaperSetListItem,
    PaperSetOut,
)
from app.services.answer_key import load_set_answers
from app.services.paper_set_extraction import (
    PaperSetExtractionError,
    start_paper_set_extraction,
)
from app.services.question_validation import check_question

router = APIRouter(prefix="/api", tags=["paper-sets"])


def _set_out(row: PaperSet) -> PaperSetOut:
    data = PaperSetOut.model_validate(row)
    data.answers = {
        str(number): letter
        for number, letter in load_set_answers(row.answer_json).items()
    }
    return data


@router.get("/paper-sets", response_model=list[PaperSetListItem])
async def list_all_paper_sets(
    db: Annotated[AsyncSession, Depends(get_db)],
    material_id: str = "",
) -> list[PaperSetListItem]:
    statement = (
        select(PaperSet, Material.title)
        .join(Material, PaperSet.material_id == Material.id)
        .order_by(Material.created_at.desc(), PaperSet.order_index)
    )
    if material_id:
        statement = statement.where(PaperSet.material_id == material_id)
    rows = (await db.execute(statement)).all()
    return [
        PaperSetListItem(
            **_set_out(paper_set).model_dump(),
            material_title=title,
        )
        for paper_set, title in rows
    ]


@router.get("/materials/{material_id}/paper-sets", response_model=list[PaperSetOut])
async def list_paper_sets(
    material_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[PaperSetOut]:
    material = await db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在。")
    rows = (
        await db.execute(
            select(PaperSet)
            .where(PaperSet.material_id == material_id)
            .order_by(PaperSet.order_index)
        )
    ).scalars()
    return [_set_out(row) for row in rows]


@router.get("/paper-sets/{set_id}", response_model=PaperSetOut)
async def get_paper_set(
    set_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PaperSetOut:
    row = await db.get(PaperSet, set_id)
    if row is None:
        raise HTTPException(status_code=404, detail="套卷不存在。")
    return _set_out(row)


@router.put("/paper-sets/{set_id}/answers", response_model=PaperSetOut)
async def update_paper_set_answers(
    set_id: str,
    payload: PaperSetAnswerUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PaperSetOut:
    row = await db.get(PaperSet, set_id)
    if row is None:
        raise HTTPException(status_code=404, detail="套卷不存在。")
    cleaned: dict[int, str] = {}
    for key, value in payload.answers.items():
        try:
            number = int(key)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400, detail=f"题号不合法：{key}"
            ) from exc
        letter = re.sub(r"[^A-D]", "", str(value).upper())
        if number > 0 and letter:
            cleaned[number] = letter

    row.answer_json = json.dumps(
        {str(number): letter for number, letter in sorted(cleaned.items())},
        ensure_ascii=False,
    )
    row.answer_count = len(cleaned)
    row.expected_count = max(
        row.expected_count, row.question_count, len(cleaned)
    )

    questions = list(
        (
            await db.execute(
                select(Question).where(Question.paper_set_id == set_id)
            )
        ).scalars()
    )
    for question in questions:
        letter = cleaned.get(question.question_no, "")
        question.answer_json = (
            json.dumps({"value": letter}, ensure_ascii=False) if letter else "{}"
        )
        question.type = "multiple" if len(letter) > 1 else "single"
        ok, _ = check_question(
            qtype=question.type,
            stem=question.stem,
            options_json=question.options_json,
            answer_json=question.answer_json,
        )
        question.quality_status = (
            "approved" if ok and letter else "needs_review"
        )

    all_answered = bool(questions) and all(
        question.question_no in cleaned for question in questions
    )
    if all_answered and row.question_count >= row.expected_count:
        row.status = "ready"
        row.error = ""
    elif questions:
        row.status = "partial"
    await db.commit()
    await db.refresh(row)
    return _set_out(row)


@router.post("/paper-sets/{set_id}/extract", response_model=JobOut)
async def extract_paper_set(
    set_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> JobOut:
    try:
        job = await start_paper_set_extraction(db, set_id)
    except PaperSetExtractionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JobOut.model_validate(job)


@router.post("/exams/from-set", response_model=ExamOut)
async def exam_from_set(
    payload: ExamFromSetRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ExamOut:
    try:
        exam = await generate_exam_from_set(
            db, payload.set_id, payload.duration_minutes
        )
    except ExamError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ExamOut(**exam_summary(exam))
