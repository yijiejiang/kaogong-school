"""Question bank: browse, tag, edit and re-extract uploaded questions."""

import asyncio
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR
from app.db.models import ExtractScope, Job, Material, PaperSet, Question
from app.db.session import get_db
from app.rag.page_images import render_pages
from app.services.deepseek_tools import resolve_config
from app.services.paper_images import crop_question
from app.services.paper_set_verification import verified_question_ids
from app.services.question_assets import material_images, question_image_url
from app.services.question_context import (
    context_gap,
    context_payload,
    load_question_contexts,
    numbered_conditions,
)
from app.services.question_context_repair import ContextRepairError, repair_numbered_context
from app.services.question_extraction import start_question_extraction
from app.services.question_identity import (
    QuestionRevisionConflict,
    question_has_visuals,
    question_is_referenced,
    requires_question_image,
    revise_question,
    text_fingerprint,
)
from app.services.question_validation import answer_choices, answer_payload, check_question
from app.services.settings_service import load_llm_settings

router = APIRouter(prefix="/api/questions", tags=["questions"])


async def _revise(db: AsyncSession, row: Question) -> Question:
    try:
        return await revise_question(db, row)
    except QuestionRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class QuestionOut(BaseModel):
    id: str
    type: str
    subject: str
    module: str
    knowledge_point_id: str = ""
    knowledge_point_name: str = ""
    stem: str
    options: list[dict] = Field(default_factory=list)
    answer: str = ""
    explanation: str = ""
    difficulty: int = 3
    source: str = ""
    quality_status: str = ""
    paper_set_id: str = ""
    review_reason: str = ""
    context_review: str = ""
    context_text: str = ""
    source_pages: list[int] = Field(default_factory=list)
    material_id: str = ""
    image_url: str = ""
    page_image_url: str = ""
    material_images: list[str] = Field(default_factory=list)
    source_page: int = 0
    question_no: int = 0
    crop_bbox: list[float] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    created_at: datetime


class CropRequest(BaseModel):
    bbox: list[float]


class QuestionUpdate(BaseModel):
    type: str | None = None
    subject: str | None = None
    module: str | None = None
    stem: str | None = None
    options: list[dict] | None = None
    answer: str | None = None
    explanation: str | None = None
    difficulty: int | None = None
    tags: list[str] | None = None
    review_approved: bool = False


def _loads(value: str, default):
    try:
        parsed = json.loads(value or "")
    except json.JSONDecodeError:
        return default
    return parsed


def _question_out(row: Question, contexts: dict | None = None) -> QuestionOut:
    options = _loads(row.options_json, [])
    answer = _loads(row.answer_json, {})
    crop_bbox = _loads(row.crop_bbox_json, [])
    if not isinstance(crop_bbox, list):
        crop_bbox = []
    has_page = bool(row.image_page_path) or bool(
        row.material_id and row.source_page
    )
    value = answer.get("reference" if row.type == "short" else "value") if isinstance(answer, dict) else None
    display_answer = "、".join(answer_choices(value)) if row.type == "multiple" else str(value or "")
    context = context_payload(row, contexts or {})
    reason = context["context_review"]
    if not reason and row.quality_status == "needs_review":
        _, reason = check_question(
            qtype=row.type, stem=row.stem, options_json=row.options_json,
            answer_json=row.answer_json, rubric_json=row.rubric_json,
        )
    return QuestionOut(
        id=row.id,
        type=row.type,
        subject=row.subject,
        module=row.module,
        knowledge_point_id=row.knowledge_point_id,
        knowledge_point_name=row.knowledge_point_name,
        stem=row.stem,
        options=options if isinstance(options, list) else [],
        answer=display_answer,
        explanation=row.explanation,
        difficulty=row.difficulty,
        source=row.source,
        quality_status=row.quality_status,
        paper_set_id=row.paper_set_id,
        review_reason=reason,
        **context,
        image_url=question_image_url(row),
        page_image_url=(
            f"/api/questions/{row.id}/page-image" if has_page else ""
        ),
        material_images=material_images(row),
        source_page=row.source_page,
        question_no=row.question_no,
        crop_bbox=crop_bbox,
        tags=_loads(row.tags_json, []),
        created_at=row.created_at,
    )


@router.get("", response_model=list[QuestionOut])
async def list_questions(
    db: Annotated[AsyncSession, Depends(get_db)],
    tag: str = "",
    module: str = "",
    subject: str = "",
    material_id: str = "",
    search: str = "",
    limit: int = 200,
) -> list[QuestionOut]:
    statement = _question_query("all", tag, module, subject, material_id, search)
    rows = (await db.scalars(statement.limit(max(1, min(limit, 500))))).all()
    contexts = await load_question_contexts(db, list(rows))
    return [_question_out(row, contexts) for row in rows]


def _question_query(view: str, tag="", module="", subject="", material_id="", search=""):
    statement = select(Question).where(Question.quality_status != "archived")
    status = {"ready": "approved", "review": "needs_review", "original": "source_only"}.get(view)
    if status:
        statement = statement.where(Question.quality_status == status)
    if tag:
        statement = statement.where(
            Question.tags_json.contains(json.dumps(tag, ensure_ascii=False), autoescape=True)
        )
    if module:
        statement = statement.where(Question.module == module)
    if subject:
        statement = statement.where(Question.subject == subject)
    if material_id:
        statement = statement.where(Question.material_id == material_id)
    if search:
        statement = statement.where(Question.stem.contains(search, autoescape=True))
    return statement.order_by(Question.created_at.desc(), Question.id.desc())


class QuestionPage(BaseModel):
    items: list[QuestionOut]
    total: int


@router.get("/page", response_model=QuestionPage)
async def list_question_page(
    db: Annotated[AsyncSession, Depends(get_db)],
    view: Literal["ready", "review", "original"] = "ready", tag: str = "", module: str = "", subject: str = "",
    material_id: str = "", search: str = "", limit: int = 50, offset: int = 0,
) -> QuestionPage:
    statement = _question_query(view, tag, module, subject, material_id, search)
    total = await db.scalar(select(func.count()).select_from(statement.order_by(None).subquery()))
    rows = list(await db.scalars(statement.offset(max(0, offset)).limit(max(1, min(limit, 100)))))
    contexts = await load_question_contexts(db, rows)
    return QuestionPage(items=[_question_out(row, contexts) for row in rows], total=total or 0)


@router.get("/tags")
async def list_tags(
    db: Annotated[AsyncSession, Depends(get_db)],
    view: Literal["all", "ready", "review", "original"] = "all",
) -> dict:
    """所有标签及使用次数，用于筛选和出卷。"""
    rows = list(await db.scalars(_question_query(view).order_by(None)))
    counts: dict[str, int] = {}
    modules: dict[str, int] = {}
    for row in rows:
        for tag in _loads(row.tags_json, []):
            if not isinstance(tag, str) or not tag.strip():
                continue
            counts[tag] = counts.get(tag, 0) + 1
        if row.module:
            modules[row.module] = modules.get(row.module, 0) + 1
    tags = sorted(counts.items(), key=lambda item: item[1], reverse=True)
    return {
        "total": len(rows),
        "tags": [{"tag": tag, "count": count} for tag, count in tags],
        "modules": [
            {"module": module, "count": count}
            for module, count in sorted(
                modules.items(), key=lambda item: item[1], reverse=True
            )
        ],
    }


async def _question_page_image(
    db: AsyncSession, row: Question
) -> Path | None:
    if row.image_page_path:
        root = UPLOAD_DIR.resolve()
        path = (root / row.image_page_path).resolve()
        if root in path.parents and path.is_file():
            return path
    if not row.material_id or row.source_page <= 0:
        return None
    material = await db.get(Material, row.material_id)
    if material is None or not (material.filename or "").lower().endswith(".pdf"):
        return None
    source = (DATA_DIR / material.file_path).resolve()
    if DATA_DIR.resolve() not in source.parents or not source.is_file():
        return None
    out_dir = UPLOAD_DIR / material.id / "pages"
    rendered = await asyncio.to_thread(
        render_pages, source, [row.source_page], out_dir
    )
    if not rendered:
        return None
    row.image_page_path = (
        f"{material.id}/pages/p{row.source_page:04d}.png"
    )
    await db.commit()
    return rendered[0].path


@router.get("/{question_id}/image")
async def question_image(
    question_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    v: str = "",
) -> FileResponse:
    row = await db.get(Question, question_id)
    if row is None or not row.image_path:
        raise HTTPException(status_code=404, detail="题目图片不存在。")
    root = UPLOAD_DIR.resolve()
    path = (root / row.image_path).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="题目图片不存在。")
    headers = (
        {"Cache-Control": "public, max-age=31536000, immutable"}
        if v
        else {"Cache-Control": "public, max-age=3600"}
    )
    return FileResponse(path, headers=headers)


@router.get("/{question_id}/page-image")
async def question_page_image(    question_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FileResponse:
    row = await db.get(Question, question_id)
    if row is None:
        raise HTTPException(status_code=404, detail="题目不存在。")
    path = await _question_page_image(db, row)
    if path is None:
        raise HTTPException(status_code=404, detail="题目原页不存在。")
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/{question_id}/material/{index}")
async def question_material_image(
    question_id: str,
    index: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FileResponse:
    row = await db.get(Question, question_id)
    if row is None:
        raise HTTPException(status_code=404, detail="题目不存在。")
    try:
        paths = json.loads(row.material_images_json or "[]")
    except json.JSONDecodeError:
        paths = []
    if (
        not isinstance(paths, list)
        or index < 0
        or index >= len(paths)
        or not isinstance(paths[index], str)
    ):
        raise HTTPException(status_code=404, detail="材料图片不存在。")
    root = UPLOAD_DIR.resolve()
    path = (root / paths[index]).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="材料图片不存在。")
    media_type = (
        "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    )
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": "no-cache"},
    )


@router.post("/{question_id}/crop", response_model=QuestionOut)
async def crop_question_image(
    question_id: str,
    payload: CropRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> QuestionOut:
    row = await db.get(Question, question_id)
    if row is None:
        raise HTTPException(status_code=404, detail="题目不存在。")
    if row.quality_status in {"source_only", "archived"}:
        raise HTTPException(status_code=409, detail="该题保留给原卷或已有试卷，不能覆盖题图。")
    if not isinstance(payload.bbox, list) or len(payload.bbox) != 4:
        raise HTTPException(status_code=400, detail="裁剪框需要四个坐标。")
    try:
        values = [float(item) for item in payload.bbox]
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="裁剪框坐标不合法。") from exc
    if any(not math.isfinite(item) or item < 0 or item > 1 for item in values):
        raise HTTPException(status_code=400, detail="裁剪框坐标必须在 0–1 之间。")
    x1, x2 = sorted((values[0], values[2]))
    y1, y2 = sorted((values[1], values[3]))
    if x2 - x1 < 0.02 or y2 - y1 < 0.02:
        raise HTTPException(status_code=400, detail="裁剪区域太小。")
    bbox = [x1, y1, x2, y2]

    page = await _question_page_image(db, row)
    if page is None:
        raise HTTPException(status_code=400, detail="这道题没有可裁剪的原页。")
    referenced = await question_is_referenced(db, row.id)
    if referenced and row.paper_set_id:
        raise HTTPException(status_code=409, detail="这道套卷题已被试卷引用，请到套卷入口重新复核。")
    if referenced:
        row = await _revise(db, row)
    safe_id = Path(row.id).name
    target = UPLOAD_DIR / "questions" / f"{safe_id}.jpg"
    ok = await asyncio.to_thread(crop_question, page, target, bbox)
    if not ok:
        raise HTTPException(status_code=400, detail="裁剪失败，请调整裁剪框。")
    row.image_path = f"questions/{safe_id}.jpg"
    row.crop_bbox_json = json.dumps(bbox, ensure_ascii=False)
    if row.paper_set_id:
        await _invalidate_set_crop(db, row)
    await db.commit()
    await db.refresh(row)
    return _question_out(row, await load_question_contexts(db, [row]))


@router.patch("/{question_id}", response_model=QuestionOut)
async def update_question(
    question_id: str,
    payload: QuestionUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> QuestionOut:
    row = await db.get(Question, question_id)
    if row is None:
        raise HTTPException(status_code=404, detail="题目不存在。")
    if row.quality_status in {"source_only", "archived"}:
        raise HTTPException(status_code=409, detail="请从原卷或答案册维护这道题。")
    data = payload.model_dump(exclude_none=True)
    changes = {key: data[key] for key in ("type", "subject", "module", "stem", "explanation") if key in data}
    qtype = changes.get("type", row.type)
    if qtype not in {"single", "multiple", "short"}:
        raise HTTPException(status_code=422, detail="题型不合法。")
    if data.get("difficulty") is not None:
        changes["difficulty"] = max(1, min(5, int(data["difficulty"])))
    if data.get("options") is not None:
        changes["options_json"] = json.dumps(data["options"], ensure_ascii=False)
    if "answer" in data:
        answer = answer_payload(qtype, data["answer"])
        if data["answer"].strip() and not answer:
            raise HTTPException(status_code=422, detail="答案格式与题型不匹配。")
        previous = _loads(row.answer_json, {})
        same_choices = isinstance(previous, dict) and answer_payload(qtype, previous.get("value")) == answer
        if not (row.paper_set_id and qtype == row.type and same_choices):
            changes["answer_json"] = json.dumps(answer, ensure_ascii=False)
    if data.get("tags") is not None:
        tags = [
            str(tag).strip()[:32]
            for tag in data["tags"]
            if str(tag).strip()
        ][:10]
        changes["tags_json"] = json.dumps(tags, ensure_ascii=False)
    changes = {key: value for key, value in changes.items() if getattr(row, key) != value}
    approving = payload.review_approved and row.quality_status == "needs_review"
    if approving and row.paper_set_id:
        raise HTTPException(status_code=409, detail="套卷题请在套卷入口复核。")
    if not changes and not approving:
        return _question_out(row, await load_question_contexts(db, [row]))
    if approving or changes.keys() & {"type", "stem", "options_json", "answer_json"}:
        if row.paper_set_id and "answer_json" in changes:
            raise HTTPException(status_code=409, detail="请在套卷答案册维护标准答案。")
        stem = changes.get("stem", row.stem)
        options = changes.get("options_json", row.options_json)
        ok, reason = check_question(
            qtype=qtype, stem=stem, options_json=options,
            answer_json=changes.get("answer_json", row.answer_json), rubric_json=row.rubric_json,
        )
        if not ok and (approving or reason != "答案缺失"):
            raise HTTPException(status_code=422, detail=reason)
        if not row.paper_set_id:
            needs_image = (
                row.source == "vision" or requires_question_image(stem, options)
            ) and (not question_has_visuals(row) or not row.crop_bbox_json)
            if approving and needs_image:
                raise HTTPException(status_code=422, detail="请先补齐并裁好题目所需的原图。")
            gap = context_gap(
                stem, options, material_text=row.context_id,
                has_visuals=question_has_visuals(row) and not needs_image,
            )
            previous_gap = row.context_review
            if not gap and (
                (previous_gap == "缺少作答所需的原图或表格" and question_has_visuals(row))
                or (previous_gap == "缺少题干列出的作答条件" and numbered_conditions(stem))
            ):
                previous_gap = ""
            if approving and (gap or previous_gap):
                raise HTTPException(status_code=422, detail=gap or previous_gap)
            active = (approving or row.quality_status == "approved") and ok and not needs_image and not gap
            changes["quality_status"] = "approved" if active else "needs_review"
            changes["context_review"] = gap or previous_gap
        changes["content_hash"] = text_fingerprint(stem, options)
    if await question_is_referenced(db, row.id):
        if row.paper_set_id:
            raise HTTPException(status_code=409, detail="这道套卷题已被试卷引用，请到套卷入口重新复核。")
        row = await _revise(db, row)
    for key, value in changes.items():
        setattr(row, key, value)
    if row.paper_set_id and changes.keys() & {"stem", "options_json", "type"}:
        await _invalidate_set_crop(db, row)
    await db.commit()
    await db.refresh(row)
    return _question_out(row, await load_question_contexts(db, [row]))


@router.post("/{question_id}/context/recheck", response_model=QuestionOut)
async def recheck_question_context(
    question_id: str, db: Annotated[AsyncSession, Depends(get_db)],
) -> QuestionOut:
    row = await db.get(Question, question_id)
    if row is None:
        raise HTTPException(status_code=404, detail="题目不存在。")
    try:
        llm = await load_llm_settings(db)
        row = await repair_numbered_context(db, row, resolve_config(llm))
    except (ContextRepairError, QuestionRevisionConflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _question_out(row, await load_question_contexts(db, [row]))


async def _invalidate_set_crop(db: AsyncSession, row: Question) -> None:
    row.quality_status = "needs_review"
    paper_set = await db.get(PaperSet, row.paper_set_id)
    if paper_set is None:
        return
    verified = verified_question_ids(paper_set.raw_json)
    if verified is None or row.id not in verified:
        return
    verified.remove(row.id)
    raw = json.loads(paper_set.raw_json)
    raw["verified_question_ids"] = sorted(verified)
    errors = raw.setdefault("verification_errors", {})
    errors[str(row.question_no)] = "题目或裁图已修改，待重新复核"
    paper_set.raw_json = json.dumps(raw, ensure_ascii=False)
    paper_set.status = "partial"


@router.delete("/{question_id}")
async def delete_question(
    question_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    row = await db.get(Question, question_id)
    if row is None:
        raise HTTPException(status_code=404, detail="题目不存在。")
    if row.quality_status == "source_only" or (row.paper_set_id and await question_is_referenced(db, row.id)):
        raise HTTPException(status_code=409, detail="这道题正在用于原卷或已有套卷，无法移出。")
    row.quality_status = "archived"
    await db.commit()
    return {"ok": True}


@router.post("/extract/{material_id}")
async def extract_from_material(
    material_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    force: bool = False,
) -> dict:
    """把题目抽取排成后台任务并立即返回。

    一份大资料要抽几百道题、跑几分钟 LLM，做成同步请求的话浏览器会先超时，
    界面上看起来就是「点了没反应」。
    """
    material = await db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在。")
    job = await start_question_extraction(db, material_id, force=force)
    return {"status": "accepted", "job_id": job.id, "message": job.message}


@router.get("/extract/jobs/{job_id}")
async def extract_job_status(
    job_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    job = await db.get(Job, job_id)
    if job is None or job.type != "question_extract":
        raise HTTPException(status_code=404, detail="任务不存在。")
    result = {}
    try:
        result = json.loads(job.result_json or "{}")
    except json.JSONDecodeError:
        result = {}
    return {
        "id": job.id,
        "status": job.status,
        "progress": job.progress,
        "message": job.message,
        "error": job.error,
        "result": result,
    }


@router.get("/extract/scopes/{material_id}")
async def list_extract_scopes(
    material_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    kind: str = "question",
) -> dict:
    """查看一份资料的抽取范围清单：哪一段抽到了、哪一段失败、哪一段为空。"""
    rows = list(
        (
            await db.execute(
                select(ExtractScope)
                .where(
                    ExtractScope.material_id == material_id,
                    ExtractScope.kind == kind,
                )
                .order_by(ExtractScope.order_index)
            )
        ).scalars()
    )
    return {
        "total": len(rows),
        "scopes": [
            {
                "id": row.id,
                "scope_key": row.scope_key,
                "title": row.title,
                "page_start": row.page_start,
                "page_end": row.page_end,
                "status": row.status,
                "attempts": row.attempts,
                "found": row.found,
                "error": row.error,
            }
            for row in rows
        ],
    }


@router.post("/extract/scopes/{scope_id}/retry")
async def retry_extract_scope(
    scope_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """只重跑一个范围，不影响其它已完成的段落。"""
    scope = await db.get(ExtractScope, scope_id)
    if scope is None:
        raise HTTPException(status_code=404, detail="范围不存在。")
    scope.status = "pending"
    scope.error = ""
    scope.attempts += 1
    await db.commit()
    job = await start_question_extraction(
        db, scope.material_id, only_scope=scope.id
    )
    return {"status": "accepted", "job_id": job.id, "scope": scope.scope_key}


@router.get("/stats")
async def question_stats(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    active = Question.quality_status != "archived"
    total = await db.scalar(select(func.count()).select_from(Question).where(active))
    by_source = (
        await db.execute(
            select(Question.source, func.count()).where(active).group_by(Question.source)
        )
    ).all()
    return {
        "total": total or 0,
        "by_source": [
            {"source": source or "seed", "count": count}
            for source, count in by_source
        ],
    }
