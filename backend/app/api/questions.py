"""Question bank: browse, tag, edit and re-extract uploaded questions."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR
from app.db.models import ExtractScope, Job, Material, Question
from app.db.session import get_db
from app.rag.page_images import render_pages
from app.services.paper_images import crop_question
from app.services.question_assets import material_images
from app.services.question_extraction import start_question_extraction

router = APIRouter(prefix="/api/questions", tags=["questions"])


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


def _loads(value: str, default):
    try:
        parsed = json.loads(value or "")
    except json.JSONDecodeError:
        return default
    return parsed


def _question_out(row: Question) -> QuestionOut:
    options = _loads(row.options_json, [])
    answer = _loads(row.answer_json, {})
    crop_bbox = _loads(row.crop_bbox_json, [])
    if not isinstance(crop_bbox, list):
        crop_bbox = []
    has_page = bool(row.image_page_path) or bool(
        row.material_id and row.source_page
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
        answer=str(answer.get("value") or "") if isinstance(answer, dict) else "",
        explanation=row.explanation,
        difficulty=row.difficulty,
        source=row.source,
        material_id=row.material_id,
        image_url=(
            f"/api/questions/{row.id}/image" if row.image_path else ""
        ),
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
    statement = select(Question).order_by(Question.created_at.desc())
    if tag:
        statement = statement.where(
            Question.tags_json.contains(json.dumps(tag, ensure_ascii=False)[1:-1])
        )
    if module:
        statement = statement.where(Question.module == module)
    if subject:
        statement = statement.where(Question.subject == subject)
    if material_id:
        statement = statement.where(Question.material_id == material_id)
    if search:
        statement = statement.where(Question.stem.contains(search))
    rows = (
        await db.execute(statement.limit(max(1, min(limit, 500))))
    ).scalars()
    return [_question_out(row) for row in rows]


@router.get("/tags")
async def list_tags(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """所有标签及使用次数，用于筛选和出卷。"""
    rows = list((await db.execute(select(Question))).scalars())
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
) -> FileResponse:
    row = await db.get(Question, question_id)
    if row is None or not row.image_path:
        raise HTTPException(status_code=404, detail="题目图片不存在。")
    root = UPLOAD_DIR.resolve()
    path = (root / row.image_path).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="题目图片不存在。")
    return FileResponse(
        path,
        headers={"Cache-Control": "no-cache"},
    )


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
    if not isinstance(payload.bbox, list) or len(payload.bbox) != 4:
        raise HTTPException(status_code=400, detail="裁剪框需要四个坐标。")
    try:
        values = [float(item) for item in payload.bbox]
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="裁剪框坐标不合法。") from exc
    if any(item < 0 or item > 1 for item in values):
        raise HTTPException(status_code=400, detail="裁剪框坐标必须在 0–1 之间。")
    x1, x2 = sorted((values[0], values[2]))
    y1, y2 = sorted((values[1], values[3]))
    if x2 - x1 < 0.02 or y2 - y1 < 0.02:
        raise HTTPException(status_code=400, detail="裁剪区域太小。")
    bbox = [x1, y1, x2, y2]

    page = await _question_page_image(db, row)
    if page is None:
        raise HTTPException(status_code=400, detail="这道题没有可裁剪的原页。")
    safe_id = Path(row.id).name
    target = UPLOAD_DIR / "questions" / f"{safe_id}.jpg"
    ok = await asyncio.to_thread(crop_question, page, target, bbox)
    if not ok:
        raise HTTPException(status_code=400, detail="裁剪失败，请调整裁剪框。")
    row.image_path = f"questions/{safe_id}.jpg"
    row.crop_bbox_json = json.dumps(bbox, ensure_ascii=False)
    await db.commit()
    await db.refresh(row)
    return _question_out(row)


@router.patch("/{question_id}", response_model=QuestionOut)
async def update_question(
    question_id: str,
    payload: QuestionUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> QuestionOut:
    row = await db.get(Question, question_id)
    if row is None:
        raise HTTPException(status_code=404, detail="题目不存在。")
    data = payload.model_dump(exclude_unset=True)
    for field in ("type", "subject", "module", "stem", "explanation"):
        if field in data and data[field] is not None:
            setattr(row, field, str(data[field]))
    if data.get("difficulty") is not None:
        row.difficulty = max(1, min(5, int(data["difficulty"])))
    if data.get("options") is not None:
        row.options_json = json.dumps(data["options"], ensure_ascii=False)
    if data.get("answer") is not None:
        value = str(data["answer"]).strip().upper()
        row.answer_json = json.dumps(
            {"value": value} if value else {}, ensure_ascii=False
        )
    if data.get("tags") is not None:
        tags = [
            str(tag).strip()[:32]
            for tag in data["tags"]
            if str(tag).strip()
        ][:10]
        row.tags_json = json.dumps(tags, ensure_ascii=False)
    await db.commit()
    await db.refresh(row)
    return _question_out(row)


@router.delete("/{question_id}")
async def delete_question(
    question_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    row = await db.get(Question, question_id)
    if row is None:
        raise HTTPException(status_code=404, detail="题目不存在。")
    await db.delete(row)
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
    if job is None:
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
    total = (await db.execute(select(func.count()).select_from(Question))).scalar()
    by_source = (
        await db.execute(
            select(Question.source, func.count()).group_by(Question.source)
        )
    ).all()
    return {
        "total": total or 0,
        "by_source": [
            {"source": source or "seed", "count": count}
            for source, count in by_source
        ],
    }
