"""套卷识别结果、按套解析和按套出卷。"""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Material, PaperSet
from app.db.session import get_db
from app.exams.service import ExamError, exam_summary, generate_exam_from_set
from app.schemas.exams import ExamOut
from app.schemas.materials import JobOut
from app.schemas.paper_sets import (
    ExamFromSetRequest,
    PaperSetAnswerUpdate,
    PaperSetListItem,
    PaperSetOut,
    PaperSetReviewItem,
)
from app.services.answer_key import load_set_answers
from app.services.paper_set_answers import PaperAnswerError, save_paper_set_answers
from app.services.paper_set_extraction import (
    PaperSetExtractionError,
    start_paper_set_extraction,
)
from app.services.paper_set_verification import verified_question_ids
from app.services.question_identity import QuestionRevisionConflict

router = APIRouter(prefix="/api", tags=["paper-sets"])


def _set_out(row: PaperSet) -> PaperSetOut:
    data = PaperSetOut.model_validate(row)
    verified = verified_question_ids(row.raw_json)
    data.verified_question_count = len(verified or ())
    data.needs_revalidation = row.status in {"ready", "partial"} and verified is None
    data.answers = {
        str(number): letter
        for number, letter in load_set_answers(row.answer_json).items()
    }
    data.embedded_answer_count = len(json.loads(row.answer_evidence_json or "{}"))
    data.answer_review_items = [
        PaperSetReviewItem(question_no=int(number), reason=item["reason"], suggested_page=item.get("page"))
        for number, item in json.loads(row.answer_issues_json or "{}").items()
    ]
    try:
        raw = json.loads(row.raw_json or "{}")
    except json.JSONDecodeError:
        return data
    if not isinstance(raw, dict):
        return data
    questions = raw.get("questions")
    results = raw.get("verification_errors")
    if not isinstance(questions, list):
        return data

    seen: set[int] = set()
    for question in questions:
        if not isinstance(question, dict):
            continue
        number = question.get("no")
        if type(number) is not int or number <= 0 or number in seen:
            continue
        seen.add(number)
        reason = results.get(str(number)) if isinstance(results, dict) else None
        if not isinstance(reason, str) or not reason:
            continue
        regions = question.get("regions")
        first = regions[0] if isinstance(regions, list) and regions else None
        page = first.get("pdf_page") if isinstance(first, dict) else None
        if type(page) is not int or not row.start_page <= page <= row.end_page:
            page = None
        data.review_items.append(
            PaperSetReviewItem(question_no=number, reason=reason, suggested_page=page)
        )
    if isinstance(results, dict):
        data.review_items.extend(
            PaperSetReviewItem(question_no=int(number), reason="原题尚未识别")
            for number in data.answers
            if int(number) not in seen
        )
    data.review_items.sort(key=lambda item: item.question_no)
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
    try:
        row = await save_paper_set_answers(db, set_id, payload.answers)
    except PaperAnswerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except QuestionRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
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
            db, payload.set_id, payload.duration_minutes, presentation=payload.presentation
        )
    except ExamError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ExamOut(**exam_summary(exam))
