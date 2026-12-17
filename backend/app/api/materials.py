import asyncio
import json
from pathlib import Path
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
)
from fastapi.responses import FileResponse, Response
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR
from app.db.models import Chunk, Job, Material, MaterialPdfPage, PaperSet
from app.db.session import get_db
from app.rag.embeddings import get_embedding_service
from app.rag.index import search_knowledge
from app.rag.parsers import ParseError, UnsafeUrl
from app.schemas.materials import (
    ChunkOut,
    JobOut,
    KnowledgeCardHit,
    MaterialDetail,
    MaterialOut,
    OcrEngine,
    PdfMode,
    PdfPageOut,
    ReindexRequest,
    SearchHit,
    SearchRequest,
    SearchResponse,
    UrlImportRequest,
)
from app.services.ingestion import (
    attach_answer_pdf,
    create_sample_material,
    create_uploaded_material,
    create_url_material,
    delete_material,
    latest_job_for_material,
    reindex_material,
)
from app.services.settings_service import load_llm_settings
from app.services.study_jobs import REPORT_SCOPE, STUDY_TYPES

router = APIRouter(prefix="/api", tags=["materials"])


@router.post("/materials/upload", response_model=MaterialOut)
async def upload_material(
    file: Annotated[UploadFile, File(...)],
    db: Annotated[AsyncSession, Depends(get_db)],
    extract_questions: Annotated[bool, Form()] = True,
    answer_file: Annotated[UploadFile | None, File()] = None,
    paper_book: Annotated[bool, Form()] = False,
    pdf_mode: Annotated[PdfMode, Form()] = "auto",
    ocr_engine: Annotated[OcrEngine, Form()] = "deepseek",
) -> MaterialOut:
    try:
        material = await create_uploaded_material(
            db,
            file,
            extract_questions=extract_questions,
            answer_file=answer_file,
            paper_book=paper_book,
            pdf_mode=pdf_mode,
            ocr_engine=ocr_engine,
        )
    except ParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return MaterialOut.model_validate(material)


@router.post("/materials/import-url", response_model=MaterialOut)
async def import_url(
    payload: UrlImportRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MaterialOut:
    try:
        material = await create_url_material(
            db, payload.url, extract_questions=payload.extract_questions,
            pdf_mode=payload.pdf_mode, ocr_engine=payload.ocr_engine,
        )
    except UnsafeUrl as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return MaterialOut.model_validate(material)


@router.post("/materials/seed-sample", response_model=MaterialOut)
async def seed_sample(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MaterialOut:
    try:
        material = await create_sample_material(db)
    except ParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return MaterialOut.model_validate(material)


@router.get("/materials", response_model=list[MaterialOut])
async def list_materials(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[MaterialOut]:
    result = await db.execute(select(Material).order_by(Material.created_at.desc()))
    return [MaterialOut.model_validate(material) for material in result.scalars()]


@router.get("/materials/{material_id}", response_model=MaterialDetail)
async def get_material(
    material_id: str, db: Annotated[AsyncSession, Depends(get_db)]
) -> MaterialDetail:
    material = await db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在。")

    result = await db.execute(
        select(Chunk)
        .where(Chunk.material_id == material_id)
        .order_by(Chunk.chunk_index)
        .limit(400)
    )
    chunks: list[ChunkOut] = []
    for chunk in result.scalars():
        try:
            tags = json.loads(chunk.tags_json or "[]")
        except json.JSONDecodeError:
            tags = []
        try:
            labels = json.loads(chunk.labels_json or "[]")
        except json.JSONDecodeError:
            labels = []
        try:
            figure_paths = json.loads(chunk.figure_paths_json or "[]")
        except json.JSONDecodeError:
            figure_paths = []
        if not isinstance(figure_paths, list):
            figure_paths = []
        figure_urls = [
            f"/api/materials/{chunk.material_id}/figures/"
            f"{Path(str(name)).name}"
            for name in figure_paths
            if name
        ]
        chunks.append(
            ChunkOut(
                id=chunk.id,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                page=chunk.page,
                time_start=chunk.time_start,
                time_end=chunk.time_end,
                frame_url=(
                    f"/api/materials/{chunk.material_id}/frames/"
                    f"{chunk.frame_path.rsplit('/', 1)[-1]}"
                    if chunk.frame_path
                    else ""
                ),
                page_image_url=(
                    f"/api/materials/{chunk.material_id}/page-images/{chunk.page}"
                    if chunk.page
                    and material.filename.lower().endswith(".pdf")
                    else ""
                ),
                figure_urls=figure_urls,
                heading=chunk.heading,
                heading_path=chunk.heading_path,
                chunk_type=chunk.chunk_type,
                subject=chunk.subject,
                module=chunk.module,
                knowledge_point_id=chunk.knowledge_point_id,
                knowledge_point_name=chunk.knowledge_point_name,
                tags=tags,
                labels=labels,
            )
        )
    return MaterialDetail(material=MaterialOut.model_validate(material), chunks=chunks)


@router.get("/materials/{material_id}/frames/{filename}")
async def get_material_frame(
    material_id: str,
    filename: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FileResponse:
    material = await db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在。")
    if not filename or Path(filename).name != filename:
        raise HTTPException(status_code=400, detail="文件名不合法。")

    path = (DATA_DIR / "frames" / material_id / filename).resolve()
    frames_root = (DATA_DIR / "frames" / material_id).resolve()
    if frames_root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="关键帧不存在。")
    return FileResponse(path)


@router.get("/materials/{material_id}/page-images/{page}")
async def get_material_page_image(
    material_id: str,
    page: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FileResponse:
    """按需把 PDF 的某一页渲染成 PNG，已经渲染过就直接用缓存。"""
    material = await db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在。")
    if page < 1 or (material.pdf_page_count and page > material.pdf_page_count):
        raise HTTPException(status_code=400, detail="页码不合法。")
    if not material.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=404, detail="这份资料没有原页图。")

    source = (DATA_DIR / material.file_path).resolve()
    if DATA_DIR.resolve() not in source.parents or not source.is_file():
        raise HTTPException(status_code=404, detail="原始文件不存在。")

    out_dir = UPLOAD_DIR / material.id / "pages"
    target = out_dir / f"p{page:04d}.png"
    if not target.is_file():
        from app.rag.page_images import render_pages

        rendered = await asyncio.to_thread(
            render_pages, source, [page], out_dir
        )
        if not rendered:
            raise HTTPException(status_code=404, detail="这一页不存在。")
    return FileResponse(
        target,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


async def _answer_pdf_path(db: AsyncSession, material_id: str) -> Path:
    material = await db.get(Material, material_id)
    if material is None or not material.answer_file_path:
        raise HTTPException(status_code=404, detail="没有已上传的答案册。")
    root = (UPLOAD_DIR / material.id / "answers").resolve()
    path = (DATA_DIR / material.answer_file_path).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="答案册文件不存在。")
    return path


def _read_answer_pdf(path: Path, page: int | None = None) -> int | bytes:
    import pymupdf

    try:
        with pymupdf.open(path) as pdf:
            if pdf.needs_pass or not pdf.page_count:
                raise HTTPException(status_code=422, detail="无法读取答案册 PDF。")
            if page is None:
                return pdf.page_count
            if not 1 <= page <= pdf.page_count:
                raise HTTPException(status_code=404, detail="答案册没有这一页。")
            return pdf[page - 1].get_pixmap(dpi=150, alpha=False).tobytes("png")
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="无法读取答案册 PDF。") from exc


@router.get("/materials/{material_id}/answer-pdf")
async def get_answer_pdf_info(
    material_id: str, db: Annotated[AsyncSession, Depends(get_db)],
    set_id: str = "", question_no: int | None = None,
) -> dict:
    source = await _answer_pdf_path(db, material_id)
    total = await asyncio.to_thread(_read_answer_pdf, source)
    page = None
    if set_id:
        paper = await db.get(PaperSet, set_id)
        if paper is None or paper.material_id != material_id:
            raise HTTPException(status_code=404, detail="套卷不存在。")
        titles = list(await db.scalars(select(PaperSet.title).where(PaperSet.material_id == material_id)))
        from app.services.answer_key import find_answer_pdf_page

        page = await asyncio.to_thread(find_answer_pdf_page, source, paper.title, titles, question_no)
    return {"page_count": total, **({"suggested_page": page} if set_id else {})}


@router.get("/materials/{material_id}/answer-page-images/{page}")
async def get_answer_page_image(
    material_id: str, page: int, db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    source = await _answer_pdf_path(db, material_id)
    data = await asyncio.to_thread(_read_answer_pdf, source, page)
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/materials/{material_id}/figures/{filename}")
async def get_material_figure(
    material_id: str,
    filename: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FileResponse:
    material = await db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在。")
    if not filename or Path(filename).name != filename:
        raise HTTPException(status_code=400, detail="文件名不合法。")

    root = (UPLOAD_DIR / material.id / "figures").resolve()
    path = (root / filename).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="图形不存在。")
    return FileResponse(
        path,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/materials/{material_id}/coverage")
async def get_pdf_coverage(
    material_id: str, db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    material = await db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在。")
    pages = (await db.scalars(select(MaterialPdfPage).where(
        MaterialPdfPage.material_id == material_id
    ).order_by(MaterialPdfPage.page))).all()
    job = await latest_job_for_material(db, material_id)
    return {
        "total": material.pdf_page_count,
        "pages": [PdfPageOut.model_validate(page) for page in pages],
        "indexed": await db.scalar(select(func.count(distinct(Chunk.page))).where(
            Chunk.material_id == material_id
        )) if material.filename.lower().endswith(".pdf") else 0,
        "job": JobOut.model_validate(job) if job else None,
    }


@router.post("/materials/{material_id}/answers", response_model=MaterialOut)
async def attach_answers(
    material_id: str,
    file: Annotated[UploadFile, File(...)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MaterialOut:
    try:
        return MaterialOut.model_validate(await attach_answer_pdf(db, material_id, file))
    except ParseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/materials/{material_id}/reindex", response_model=MaterialOut)
async def reindex(
    material_id: str, db: Annotated[AsyncSession, Depends(get_db)],
    payload: ReindexRequest | None = None,
) -> MaterialOut:
    try:
        material = await reindex_material(db, material_id, payload)
    except ParseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return MaterialOut.model_validate(material)


@router.delete("/materials/{material_id}")
async def remove_material(
    material_id: str, db: Annotated[AsyncSession, Depends(get_db)]
) -> dict:
    try:
        deleted = await delete_material(db, material_id)
    except ParseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="资料不存在。")
    return {"ok": True}


@router.get("/jobs/{job_id}", response_model=JobOut)
async def get_job(
    job_id: str, db: Annotated[AsyncSession, Depends(get_db)]
) -> JobOut:
    job = await db.get(Job, job_id)
    if job is None or job.type in (*STUDY_TYPES, REPORT_SCOPE):
        raise HTTPException(status_code=404, detail="任务不存在。")
    return JobOut.model_validate(job)


@router.post("/search", response_model=SearchResponse)
async def search(
    payload: SearchRequest, db: Annotated[AsyncSession, Depends(get_db)]
) -> SearchResponse:
    llm = await load_llm_settings(db)
    embedder = get_embedding_service(llm)
    data = await search_knowledge(
        db,
        payload.query,
        embedder,
        top_k=payload.top_k,
        subject=payload.subject,
        module=payload.module,
    )
    return SearchResponse(
        query=payload.query,
        results=[SearchHit(**hit) for hit in data["chunks"]],
        cards=[KnowledgeCardHit(**card) for card in data["cards"]],
    )
