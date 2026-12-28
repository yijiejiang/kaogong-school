import asyncio
import json
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR
from app.db.models import Attempt, Exam, Material
from app.db.session import get_db
from app.exams.reviews import ReviewError, list_mistakes, question_review
from app.exams.service import (
    ExamError,
    delete_exam,
    exam_summary,
    generate_exam,
    get_attempt_state,
    get_exam_take,
    get_report,
    list_attempts,
    list_exams,
    retry_attempt_grading,
    save_answers,
    set_attempt_timer,
    start_attempt,
    submit_attempt,
)
from app.schemas.exams import (
    AnswerSaveRequest,
    AttemptStart,
    AttemptState,
    AttemptSummary,
    AttemptTimer,
    AttemptTimerUpdate,
    ExamGenerateRequest,
    ExamOut,
    ExamTake,
    SubmitRequest,
)
from app.services.paper_set_pdf import copy_pdf_pages, original_pdf_path
from app.services.settings_service import load_llm_settings

router = APIRouter(prefix="/api", tags=["exams"])


def _write_exam_pdf_cache(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(f".{uuid.uuid4().hex}.tmp")
    temp.write_bytes(data)
    temp.replace(target)


@router.get("/exams/{exam_id}/source.pdf")
async def exam_source_pdf(
    exam_id: str, db: Annotated[AsyncSession, Depends(get_db)]
) -> Response:
    exam = await db.get(Exam, exam_id)
    config = json.loads(exam.config_json or "{}") if exam and exam.source == "paper_set" else {}
    if config.get("presentation") != "pdf":
        raise HTTPException(status_code=404, detail="试卷没有可查看的原 PDF。")
    material = await db.get(Material, config["material_id"])
    path = original_pdf_path(material)
    if path is None:
        raise HTTPException(status_code=404, detail="原 PDF 不存在。")
    try:
        version = path.stat().st_mtime_ns
    except OSError:
        version = 0
    cache_path = DATA_DIR / "exam_pdfs" / f"{exam.id}-{config['material_id']}-{version}.pdf"
    try:
        if cache_path.is_file() and cache_path.stat().st_size > 0:
            data = await asyncio.to_thread(cache_path.read_bytes)
        else:
            data = await asyncio.to_thread(
                copy_pdf_pages, path, config["start_page"], config["end_page"]
            )
            try:
                await asyncio.to_thread(_write_exam_pdf_cache, cache_path, data)
            except OSError:
                pass
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(status_code=422, detail="无法读取套卷的 PDF 原页。") from exc
    return Response(
        data, media_type="application/pdf",
        headers={"Content-Disposition": "inline", "Cache-Control": "private, max-age=3600"},
    )


@router.post("/exams/generate", response_model=ExamOut)
async def generate(
    payload: ExamGenerateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ExamOut:
    llm = await load_llm_settings(db)
    try:
        exam = await generate_exam(
            db,
            payload.subject,
            payload.module,
            payload.question_count,
            payload.duration_minutes,
            payload.difficulty,
            ai_count=payload.ai_count,
            llm=llm,
            user_id=payload.user_id,
            tags=payload.tags,
        )
    except ExamError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ExamOut(**exam_summary(exam))


@router.get("/exams", response_model=list[ExamOut])
async def exams(db: Annotated[AsyncSession, Depends(get_db)]) -> list[ExamOut]:
    return [ExamOut(**item) for item in await list_exams(db)]


@router.delete("/exams/{exam_id}")
async def remove_exam(
    exam_id: str, db: Annotated[AsyncSession, Depends(get_db)]
) -> dict:
    if not await delete_exam(db, exam_id):
        raise HTTPException(status_code=404, detail="试卷不存在。")
    return {"ok": True}


@router.get("/exams/{exam_id}", response_model=ExamTake)
async def exam_detail(
    exam_id: str, db: Annotated[AsyncSession, Depends(get_db)]
) -> ExamTake:
    try:
        data = await get_exam_take(db, exam_id)
    except ExamError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ExamTake(**data)


@router.post("/exams/{exam_id}/start", response_model=AttemptStart)
async def start(
    exam_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
) -> AttemptStart:
    try:
        data = await start_attempt(db, exam_id, user_id)
    except ExamError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AttemptStart(**data)


@router.get("/attempts", response_model=list[AttemptSummary])
async def attempts(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
    exam_id: str | None = None,
) -> list[AttemptSummary]:
    return [
        AttemptSummary(**item) for item in await list_attempts(db, user_id, exam_id=exam_id)
    ]


@router.get("/attempts/{attempt_id}", response_model=AttemptState)
async def attempt_state(
    attempt_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str | None = None,
) -> AttemptState:
    try:
        data = await get_attempt_state(db, attempt_id, user_id=user_id)
    except ExamError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AttemptState(**data)


@router.put("/attempts/{attempt_id}/timer", response_model=AttemptTimer)
async def update_attempt_timer(
    attempt_id: str,
    payload: AttemptTimerUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
) -> AttemptTimer:
    try:
        state = await set_attempt_timer(db, attempt_id, user_id, payload.paused)
    except ExamError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return AttemptTimer(**state)


@router.post("/attempts/{attempt_id}/answers")
async def save(
    attempt_id: str,
    payload: AnswerSaveRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    try:
        saved = await save_answers(
            db, attempt_id, [item.model_dump() for item in payload.answers]
        )
    except ExamError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "saved": saved}


@router.post("/attempts/{attempt_id}/submit")
async def submit(
    attempt_id: str,
    payload: SubmitRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """保存答案后在后台判分，逐题讲解由报告页触发。"""
    try:
        await submit_attempt(
            db, attempt_id, [item.model_dump() for item in payload.answers]
        )
    except ExamError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    attempt = await db.get(Attempt, attempt_id)
    return {
        "status": attempt.status if attempt else "grading",
        "attempt_id": attempt_id,
    }


@router.post("/attempts/{attempt_id}/grade")
async def retry_grade(
    attempt_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    try:
        attempt = await retry_attempt_grading(db, attempt_id)
    except ExamError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"status": attempt.status, "attempt_id": attempt.id}


@router.get("/attempts/{attempt_id}/report")
async def report(
    attempt_id: str, db: Annotated[AsyncSession, Depends(get_db)]
) -> dict:
    try:
        data = await get_report(db, attempt_id)
    except ExamError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return data


@router.get("/exam-mistakes")
async def exam_mistakes(
    db: Annotated[AsyncSession, Depends(get_db)], user_id: str = "local-user"
) -> list[dict]:
    return await list_mistakes(db, user_id)


@router.get("/attempts/{attempt_id}/questions/{question_id}/review")
@router.post("/attempts/{attempt_id}/questions/{question_id}/review")
async def attempt_question_review(
    attempt_id: str,
    question_id: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
    reread: bool = False,
) -> dict:
    try:
        return await question_review(db, attempt_id, question_id, user_id, start=request.method == "POST", reread=reread)
    except ReviewError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
