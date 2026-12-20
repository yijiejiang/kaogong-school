"""纸质试卷批改：建卷、上传照片、识别、复核与提交。"""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import UPLOAD_DIR
from app.db.models import PaperGrading, PaperPage, PaperQuestion
from app.db.session import get_db
from app.services.paper_grading import (
    PaperError,
    add_page,
    create_paper,
    delete_page,
    delete_paper,
    ensure_unique_paper_title,
    page_auto_retry_pending,
    retry_page,
    start_commit,
    start_processing,
    update_question,
)

router = APIRouter(prefix="/api/paper-gradings", tags=["paper-grading"])


class PaperCreate(BaseModel):
    user_id: str = "local-user"
    client_token: str = ""
    title: str = ""
    subject: str = "行测"
    module: str = ""
    duration_minutes: int = 0


class PaperUpdate(BaseModel):
    title: str | None = None
    subject: str | None = None
    module: str | None = None
    duration_minutes: int | None = None


class PaperQuestionUpdate(BaseModel):
    stem: str | None = None
    type: str | None = None
    options: list[dict] | None = None
    student_answer: dict | None = None
    correct_answer: dict | None = None
    rubric: list[dict] | None = None
    score: float | None = None
    max_score: float | None = None
    comment: str | None = None
    module: str | None = None
    tags: list[str] | None = None
    knowledge_point_id: str | None = None
    included: bool | None = None


def _loads(value: str, default):
    try:
        data = json.loads(value or "")
    except json.JSONDecodeError:
        return default
    return data if isinstance(data, type(default)) else default


async def _get_paper(
    db: AsyncSession, paper_id: str, user_id: str
) -> PaperGrading:
    paper = await db.get(PaperGrading, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="纸卷不存在。")
    if paper.user_id != user_id:
        raise HTTPException(status_code=403, detail="无权查看这份纸卷。")
    return paper


async def _question_payload(
    question: PaperQuestion, page_order: int | None = None
) -> dict:
    return {
        "id": question.id,
        "page_id": question.page_id,
        "page_order": page_order or 0,
        "order_index": question.order_index,
        "number": question.number,
        "type": question.type,
        "stem": question.stem,
        "options": _loads(question.options_json, []),
        "student_answer": _loads(question.student_answer_json, {}),
        "correct_answer": _loads(question.correct_answer_json, {}),
        "rubric": _loads(question.rubric_json, []),
        "score": question.score,
        "max_score": question.max_score,
        "comment": question.comment,
        "confidence": question.confidence,
        "warnings": _loads(question.warnings_json, []),
        "bbox": _loads(question.bbox_json, []),
        "has_figure": question.has_figure,
        "crop_url": (
            f"/api/paper-gradings/{question.paper_id}/questions/"
            f"{question.id}/crop"
            if question.crop_path
            else ""
        ),
        "knowledge_point_id": question.knowledge_point_id,
        "knowledge_point_name": question.knowledge_point_name,
        "kp_candidates": _loads(question.kp_candidates_json, []),
        "module": question.module,
        "tags": _loads(question.tags_json, []),
        "included": question.included,
        "status": question.status,
        "question_id": question.question_id or "",
    }


async def _paper_payload(db: AsyncSession, paper: PaperGrading) -> dict:
    pages = list(
        (
            await db.execute(
                select(PaperPage)
                .where(PaperPage.paper_id == paper.id)
                .order_by(PaperPage.order_index)
            )
        ).scalars()
    )
    questions = list(
        (
            await db.execute(
                select(PaperQuestion)
                .where(PaperQuestion.paper_id == paper.id)
                .order_by(PaperQuestion.order_index)
            )
        ).scalars()
    )
    order_by_id = {page.id: page.order_index for page in pages}
    return {
        "id": paper.id,
        "user_id": paper.user_id,
        "title": paper.title,
        "subject": paper.subject,
        "module": paper.module,
        "duration_minutes": paper.duration_minutes,
        "status": paper.status,
        "progress": paper.progress,
        "message": paper.message,
        "model": paper.model,
        "error": paper.error,
        "page_count": len(pages),
        "question_count": len(questions),
        "created_at": paper.created_at.isoformat(),
        "updated_at": paper.updated_at.isoformat(),
        "result": _loads(paper.result_json, {}),
        "pages": [
            {
                "id": page.id,
                "order_index": page.order_index,
                "width": page.width,
                "height": page.height,
                "status": page.status,
                "error": page.error,
                "attempts": page.attempts or 0,
                "error_kind": page.error_kind or "",
                "image_url": (
                    f"/api/paper-gradings/{paper.id}/pages/"
                    f"{page.id}/image"
                ),
            }
            for page in pages
        ],
        "questions": [
            await _question_payload(
                question, order_by_id.get(question.page_id, 0)
            )
            for question in questions
        ],
    }


@router.get("")
async def list_papers(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> list[dict]:
    rows = list(
        (
            await db.execute(
                select(PaperGrading)
                .where(PaperGrading.user_id == user_id)
                .order_by(PaperGrading.created_at.desc())
                .limit(50)
            )
        ).scalars()
    )
    result = []
    for paper in rows:
        page_count = (
            await db.execute(
                select(func.count(PaperPage.id)).where(
                    PaperPage.paper_id == paper.id
                )
            )
        ).scalar_one()
        question_count = (
            await db.execute(
                select(func.count(PaperQuestion.id)).where(
                    PaperQuestion.paper_id == paper.id
                )
            )
        ).scalar_one()
        pages = list(
            (
                await db.execute(
                    select(PaperPage).where(PaperPage.paper_id == paper.id)
                )
            ).scalars()
        )
        result.append(
            {
                "id": paper.id,
                "title": paper.title,
                "subject": paper.subject,
                "module": paper.module,
                "status": paper.status,
                "progress": paper.progress,
                "message": paper.message,
                "page_count": int(page_count or 0),
                "question_count": int(question_count or 0),
                "result": _loads(paper.result_json, {}),
                "auto_retry": any(
                    page_auto_retry_pending(page) for page in pages
                ),
                "created_at": paper.created_at.isoformat(),
            }
        )
    return result


@router.post("")
async def create(
    payload: PaperCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    try:
        paper = await create_paper(
            db,
            user_id=payload.user_id,
            title=payload.title,
            subject=payload.subject,
            module=payload.module,
            duration_minutes=payload.duration_minutes,
            client_token=payload.client_token,
        )
    except PaperError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await _paper_payload(db, paper)


@router.get("/{paper_id}")
async def get_paper(
    paper_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> dict:
    paper = await _get_paper(db, paper_id, user_id)
    return await _paper_payload(db, paper)


@router.delete("/{paper_id}")
async def remove_paper(
    paper_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> dict:
    paper = await _get_paper(db, paper_id, user_id)
    try:
        await delete_paper(db, paper)
    except PaperError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.patch("/{paper_id}")
async def update_paper(
    paper_id: str,
    payload: PaperUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> dict:
    paper = await _get_paper(db, paper_id, user_id)
    if paper.status in {"processing", "committing", "committed"}:
        raise HTTPException(status_code=400, detail="当前状态不能修改纸卷信息。")
    if payload.title is not None:
        new_title = payload.title.strip()[:255] or paper.title
        if new_title != paper.title:
            try:
                await ensure_unique_paper_title(
                    db, paper.user_id, new_title, exclude_id=paper.id
                )
            except PaperError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        paper.title = new_title
    if payload.subject is not None:
        paper.subject = payload.subject.strip()[:32] or paper.subject
    if payload.module is not None:
        paper.module = payload.module.strip()[:64]
    if payload.duration_minutes is not None:
        paper.duration_minutes = max(0, min(300, int(payload.duration_minutes)))
    await db.commit()
    await db.refresh(paper)
    return await _paper_payload(db, paper)


@router.post("/{paper_id}/pages")
async def upload_page(
    paper_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    file: Annotated[UploadFile, File(...)],
    order_index: Annotated[int, Form()] = 0,
    user_id: str = Query("local-user"),
) -> dict:
    paper = await _get_paper(db, paper_id, user_id)
    try:
        page = await add_page(db, paper, file, order_index)
    except PaperError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "id": page.id,
        "order_index": page.order_index,
        "width": page.width,
        "height": page.height,
        "status": page.status,
        "error": page.error,
        "attempts": page.attempts or 0,
        "error_kind": page.error_kind or "",
        "image_url": (
            f"/api/paper-gradings/{paper.id}/pages/{page.id}/image"
        ),
    }


@router.delete("/{paper_id}/pages/{page_id}")
async def remove_page(
    paper_id: str,
    page_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> dict:
    paper = await _get_paper(db, paper_id, user_id)
    try:
        await delete_page(db, paper, page_id)
    except PaperError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.post("/{paper_id}/process")
async def process_paper(
    paper_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> dict:
    paper = await _get_paper(db, paper_id, user_id)
    try:
        await start_processing(db, paper)
    except PaperError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "status": "processing"}


@router.post("/{paper_id}/pages/{page_id}/retry")
async def retry_paper_page(
    paper_id: str,
    page_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> dict:
    paper = await _get_paper(db, paper_id, user_id)
    try:
        await retry_page(db, paper, page_id)
    except PaperError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "status": "processing"}


@router.patch("/{paper_id}/questions/{question_id}")
async def patch_question(
    paper_id: str,
    question_id: str,
    payload: PaperQuestionUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> dict:
    paper = await _get_paper(db, paper_id, user_id)
    try:
        question = await update_question(
            db, paper, question_id, payload.model_dump(exclude_unset=True)
        )
    except PaperError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    page = (
        await db.get(PaperPage, question.page_id) if question.page_id else None
    )
    return await _question_payload(question, page.order_index if page else 0)


@router.post("/{paper_id}/commit")
async def commit_paper(
    paper_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> dict:
    paper = await _get_paper(db, paper_id, user_id)
    try:
        await start_commit(db, paper)
    except PaperError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "status": "committing"}


def _serve_file(relative: str) -> FileResponse:
    root = UPLOAD_DIR.resolve()
    path = (root / relative).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在。")
    return FileResponse(
        path,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/{paper_id}/pages/{page_id}/image")
async def page_image(
    paper_id: str,
    page_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FileResponse:
    page = await db.get(PaperPage, page_id)
    if page is None or page.paper_id != paper_id:
        raise HTTPException(status_code=404, detail="页面不存在。")
    if not page.processed_path:
        raise HTTPException(status_code=404, detail="页面图片不存在。")
    return _serve_file(page.processed_path)


@router.get("/{paper_id}/questions/{question_id}/crop")
async def question_crop(
    paper_id: str,
    question_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FileResponse:
    question = await db.get(PaperQuestion, question_id)
    if question is None or question.paper_id != paper_id:
        raise HTTPException(status_code=404, detail="题目不存在。")
    if not question.crop_path:
        raise HTTPException(status_code=404, detail="题目裁剪图不存在。")
    return _serve_file(question.crop_path)
