"""Material registration and background ingestion jobs."""

import asyncio
import json
import logging
import shutil
import uuid
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from urllib.parse import urlparse

from fastapi import UploadFile
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, SAMPLE_DIR, UPLOAD_DIR, get_settings
from app.db.models import (
    Answer,
    Chunk,
    ExamQuestion,
    Job,
    KnowledgeUnit,
    Material,
    MaterialPdfPage,
    PaperSet,
    Question,
)
from app.db.session import SessionLocal
from app.rag.asr import (
    AUDIO_SUFFIXES,
    AsrError,
    AsrUnavailable,
    asr_ready,
    drain_asr_seconds,
    transcribe_file,
    transcribe_video_url,
)
from app.rag.chunking import chunk_text
from app.rag.embeddings import EmbeddingError, get_embedding_service
from app.rag.extraction import extract_material_units
from app.rag.index import TaggedChunk, replace_chunks
from app.rag.parsers import (
    IMAGE_SUFFIXES,
    FetchError,
    ParsedDocument,
    ParseError,
    UnsafeUrl,
    drain_ocr_pages,
    fetch_url,
    is_public_url,
    parse_file,
    sanitize_filename,
)
from app.rag.tagging import load_prepared_points, tag_text_multi
from app.rag.video import fetch_video, is_video_url
from app.rag.video_slides import (
    VideoSlidesError,
    analyze_video,
    clear_frames,
    drain_summary_usage,
    slide_chunks,
)
from app.schemas.materials import ReindexRequest
from app.services.answer_key import (
    dump_answer_map,
    exclude_unconfirmed_trailing_answer,
    load_answer_map,
    load_set_answers,
    match_answer_sections,
    missing_answer_numbers,
    parse_answer_pdf,
    parse_answer_pdf_vision,
)
from app.services.deepseek_tools import resolve_config as resolve_deepseek
from app.services.llm import role_model_config
from app.services.paper_sets import PaperSetError, detect_paper_sets
from app.services.pdf_ingestion import INCOMPLETE, read_pdf_for_index
from app.services.question_extraction import extract_questions
from app.services.settings_service import load_llm_settings
from app.services.usage import record_service_usage, record_usage

logger = logging.getLogger(__name__)

ALLOWED_SUFFIXES = {
    ".pdf",
    ".docx",
    ".txt",
    ".md",
    ".markdown",
    *IMAGE_SUFFIXES,
    *AUDIO_SUFFIXES,
}
SAMPLE_FILENAME = "资料分析速算.md"

_tasks: set[asyncio.Task] = set()


@dataclass
class RawChunk:
    content: str
    heading: str = ""
    heading_path: str = ""
    page: int | None = None
    time_start: float | None = None
    time_end: float | None = None
    frame_path: str = ""
    page_image_path: str = ""
    figure_paths: list[str] = field(default_factory=list)


def resolve_upload_path(relative: str) -> Path:
    path = (DATA_DIR / relative).resolve()
    base = DATA_DIR.resolve()
    if base not in path.parents and path != base:
        raise ParseError("资料路径不合法。")
    return path


async def create_uploaded_material(
    db: AsyncSession,
    file: UploadFile,
    extract_questions: bool = True,
    answer_file: UploadFile | None = None,
    paper_book: bool = False,
    pdf_mode: str = "auto",
    ocr_engine: str = "deepseek",
) -> Material:
    settings = get_settings()
    filename = sanitize_filename(file.filename or "document")
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ParseError(
            "当前支持 PDF、DOCX、TXT、Markdown、PNG/JPG 图片和常见音频格式。"
        )
    if paper_book and suffix != ".pdf":
        raise ParseError("题本必须是 PDF。")
    answer_name = ""
    if answer_file is not None and answer_file.filename:
        answer_name = sanitize_filename(answer_file.filename)
        if Path(answer_name).suffix.lower() != ".pdf":
            raise ParseError("答案目前只支持 PDF。")
        if suffix != ".pdf":
            raise ParseError("题本和答案都必须是 PDF。")

    material_id = uuid.uuid4().hex
    destination = UPLOAD_DIR / material_id / filename
    destination.parent.mkdir(parents=True, exist_ok=True)

    # 分块流式落盘，避免大文件整体读进内存
    size = 0
    limit = settings.max_upload_bytes
    chunk_size = 1024 * 1024
    try:
        with destination.open("wb") as handle:
            while True:
                chunk = await file.read(chunk_size)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ParseError(
                        f"文件超过 {limit // (1024 * 1024)} MB 上限。"
                        "可以在 backend/.env 里改 MAX_UPLOAD_BYTES。"
                    )
                await asyncio.to_thread(handle.write, chunk)
    except ParseError:
        await asyncio.to_thread(shutil.rmtree, destination.parent, True)
        raise
    except Exception as exc:  # 落盘失败要和解析错误区分
        await asyncio.to_thread(shutil.rmtree, destination.parent, True)
        raise ParseError(f"文件写入失败：{exc}") from exc

    if size == 0:
        await asyncio.to_thread(shutil.rmtree, destination.parent, True)
        raise ParseError("文件为空。")

    answer_path: Path | None = None
    answer_map: dict[str, dict[int, str]] = {}
    answer_status = ""
    if answer_file is not None and answer_name:
        answer_path = UPLOAD_DIR / material_id / "answers" / answer_name
        answer_path.parent.mkdir(parents=True, exist_ok=True)
        answer_size = 0
        try:
            with answer_path.open("wb") as handle:
                while True:
                    chunk = await answer_file.read(chunk_size)
                    if not chunk:
                        break
                    answer_size += len(chunk)
                    if answer_size > limit:
                        raise ParseError("答案文件超过大小上限。")
                    await asyncio.to_thread(handle.write, chunk)
            answer_map = await asyncio.to_thread(
                parse_answer_pdf, answer_path
            )
        except ParseError:
            await asyncio.to_thread(shutil.rmtree, destination.parent, True)
            raise
        except Exception as exc:
            await asyncio.to_thread(shutil.rmtree, destination.parent, True)
            raise ParseError(f"答案 PDF 解析失败：{exc}") from exc
        if not answer_map:
            answer_status = "pending"
        else:
            answer_status = "parsed"

    pdf_page_count = 0
    if suffix == ".pdf":
        try:
            import pymupdf

            document = await asyncio.to_thread(pymupdf.open, destination)
            pdf_page_count = document.page_count
            document.close()
        except Exception:  # noqa: BLE001 - 页数拿不到就让后续再试
            pdf_page_count = 0

    if suffix in IMAGE_SUFFIXES:
        kind = "image"
    elif suffix in AUDIO_SUFFIXES:
        kind = "audio"
    else:
        kind = "file"

    doc_kind = "paper_book" if paper_book or answer_path is not None else ""
    material = Material(
        id=material_id,
        title=Path(filename).stem[:255],
        kind=kind,
        file_path=f"uploads/{material_id}/{filename}",
        filename=filename,
        mime_type=file.content_type or "",
        size_bytes=size,
        status="pending",
        extract_questions=False if doc_kind else extract_questions,
        doc_kind=doc_kind,
        answer_file_path=(
            f"uploads/{material_id}/answers/{answer_name}"
            if answer_path is not None
            else ""
        ),
        answer_filename=answer_name,
        answer_map_json=dump_answer_map(answer_map) if answer_map else "",
        answer_section_count=len(answer_map),
        answer_status=answer_status,
        pdf_page_count=pdf_page_count,
        pdf_mode=pdf_mode,
        ocr_engine=ocr_engine,
    )
    db.add(material)
    await db.commit()
    await db.refresh(material)
    await start_ingestion(db, material.id)
    return material


async def create_url_material(
    db: AsyncSession, url: str, extract_questions: bool = True,
    *, pdf_mode: str = "auto", ocr_engine: str = "deepseek",
) -> Material:
    url = url.strip()
    if not is_public_url(url):
        raise UnsafeUrl("只允许导入公网 http/https 地址。")

    host = urlparse(url).hostname or "网页资料"
    material = Material(
        id=uuid.uuid4().hex,
        title=host[:255],
        kind="video" if is_video_url(url) else "url",
        source_url=url,
        status="pending",
        extract_questions=extract_questions,
        pdf_mode=pdf_mode,
        ocr_engine=ocr_engine,
    )
    db.add(material)
    await db.commit()
    await db.refresh(material)
    await start_ingestion(db, material.id)
    return material


async def create_sample_material(db: AsyncSession) -> Material:
    sample_path = SAMPLE_DIR / SAMPLE_FILENAME
    if not sample_path.exists():
        raise ParseError("示例资料不存在，请检查 backend/samples 目录。")

    material_id = uuid.uuid4().hex
    destination = UPLOAD_DIR / material_id / SAMPLE_FILENAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(shutil.copyfile, sample_path, destination)

    material = Material(
        id=material_id,
        title="资料分析速算技巧（示例）",
        kind="sample",
        file_path=f"uploads/{material_id}/{SAMPLE_FILENAME}",
        filename=SAMPLE_FILENAME,
        mime_type="text/markdown",
        size_bytes=destination.stat().st_size,
        status="pending",
    )
    db.add(material)
    await db.commit()
    await db.refresh(material)
    await start_ingestion(db, material.id)
    return material


async def start_ingestion(
    db: AsyncSession, material_id: str, *, index_paper: bool = False, answers_only: bool = False,
) -> Job:
    job = Job(
        id=uuid.uuid4().hex,
        type="ingest",
        status="pending",
        message="等待入库",
        payload_json=json.dumps({
            "material_id": material_id, "index_paper": index_paper, "answers_only": answers_only,
        }),
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    _schedule_ingestion(job.id, material_id)
    return job


def _schedule_ingestion(job_id: str, material_id: str) -> None:
    task = asyncio.create_task(run_ingestion_job(job_id, material_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def run_ingestion_job(job_id: str, material_id: str) -> None:
    settings = get_settings()
    async with SessionLocal() as db:
        job = await db.get(Job, job_id)
        material = await db.get(Material, material_id)
        if job is None or material is None:
            return

        try:
            job.status = "processing"
            job.progress = 0.05
            job.message = "解析资料"
            material.status = "processing"
            material.error = ""
            await db.commit()

            llm = await load_llm_settings(db)
            payload = json.loads(job.payload_json)
            if material.doc_kind == "paper_book" and not payload.get("index_paper"):
                if material.answer_file_path and material.answer_status != "parsed":
                    job.message = "解析答案"
                    job.progress = 0.08
                    await db.commit()
                    async def _answer_progress(done: int, total: int) -> None:
                        job.progress = 0.08 + 0.38 * done / max(1, total)
                        job.message = f"识别答案 PDF {done}/{total} 页"
                        await db.commit()

                    try:
                        answer_map = await parse_answer_pdf_vision(
                            DATA_DIR / material.answer_file_path,
                            llm,
                            UPLOAD_DIR / material.id / "answer_pages",
                            progress=_answer_progress,
                        )
                    except Exception as exc:  # noqa: BLE001 - 失败后仍可识别套卷
                        logger.warning(
                            "answer pdf vision parse failed: %s", exc
                        )
                        answer_map = {}
                    if answer_map:
                        material.answer_map_json = dump_answer_map(answer_map)
                        material.answer_section_count = len(answer_map)
                        material.answer_status = "parsed"
                    else:
                        material.answer_status = "failed"
                    await db.commit()
                if payload.get("answers_only") and material.detection_status == "ready":
                    if material.answer_status != "parsed":
                        raise ParseError("未识别出答案册，请核对文件或重新上传。")
                    updated = await _apply_book_answers(db, material)
                    material.status = "ready"
                    job.status = "done"
                    job.progress = 1
                    job.message = f"已补充 {updated} 套试卷的答案"
                    await db.commit()
                    return
                job.message = "识别套卷"
                job.progress = 0.1
                await db.commit()

                async def _paper_progress(done: int, total: int) -> None:
                    job.progress = 0.1 + 0.8 * (done / max(1, total))
                    job.message = f"识别套卷 {done}/{total}"
                    await db.commit()

                try:
                    result = await detect_paper_sets(
                        db, material, llm, progress=_paper_progress
                    )
                except PaperSetError as exc:
                    material.status = "ready" if material.chunk_count else "failed"
                    material.detection_status = "failed"
                    material.detection_error = str(exc)[:1000]
                    material.error = str(exc)[:1000]
                    job.status = "failed"
                    job.message = "套卷识别失败"
                    job.error = str(exc)[:1000]
                    await db.commit()
                    return
                material.status = "ready"
                material.error = ""
                material.detection_status = "ready"
                job.status = "done"
                job.progress = 1.0
                job.message = f"识别到 {result['sections']} 个套卷"
                job.result_json = json.dumps(result, ensure_ascii=False)
                await db.commit()
                return

            deepseek = resolve_deepseek(llm)
            slide_items: list[dict] | None = None
            video_ocr_pages = 0
            pdf_ocr_pages = 0
            pdf_incomplete: int | None = None
            if material.kind == "url":
                async def _index_url_pdf(content: bytes, filename: str) -> ParsedDocument:
                    nonlocal pdf_incomplete, pdf_ocr_pages
                    source = UPLOAD_DIR / material.id / filename
                    source.parent.mkdir(parents=True, exist_ok=True)
                    await asyncio.to_thread(source.write_bytes, content)
                    material.file_path = str(source.relative_to(DATA_DIR))
                    material.filename = filename
                    material.mime_type = "application/pdf"
                    material.size_bytes = len(content)
                    material.kind = "file"
                    material.title = source.stem[:255]
                    await db.commit()
                    parsed, pdf_incomplete, pdf_ocr_pages = await read_pdf_for_index(
                        db, material, job, source, llm
                    )
                    return parsed

                parsed = await fetch_url(
                    material.source_url, settings.max_url_bytes, deepseek, on_pdf=_index_url_pdf,
                )
            elif material.kind == "video":
                transcriber = (
                    partial(transcribe_video_url, llm=llm)
                    if asr_ready(llm)
                    else None
                )
                clear_frames(material.id)
                try:
                    analysis = await analyze_video(
                        material.source_url,
                        material.id,
                        llm,
                        settings.max_url_bytes,
                        transcriber=transcriber,
                    )
                    slide_items = slide_chunks(analysis)
                    video_ocr_pages = analysis.ocr_pages
                    text = "\n\n".join(
                        item["content"] for item in slide_items
                    )
                    parsed = ParsedDocument(
                        title=analysis.title,
                        text=text,
                        pages=[(1, text)],
                        kind="video",
                        mime_type="text/vtt",
                        warning=analysis.warning,
                    )
                except VideoSlidesError as exc:
                    video_ocr_pages = exc.ocr_pages
                    parsed = await fetch_video(
                        material.source_url,
                        settings.max_url_bytes,
                        transcriber=transcriber,
                    )
                    parsed.warning = "；".join(
                        item
                        for item in (
                            f"逐页解析失败，已回退字幕/语音稿：{exc}",
                            parsed.warning,
                        )
                        if item
                    )
            elif material.kind == "audio":
                path = resolve_upload_path(material.file_path)
                if not path.exists():
                    raise ParseError("原始音频不存在，请重新上传。")
                try:
                    result = await transcribe_file(
                        path, llm, filename=material.filename, deepseek=deepseek
                    )
                except AsrUnavailable as exc:
                    raise ParseError(str(exc)) from exc
                except AsrError as exc:
                    raise ParseError(f"语音转写失败：{exc}") from exc
                parsed = ParsedDocument(
                    title=material.title or path.stem,
                    text=result.text,
                    pages=[(1, result.text)],
                    kind="audio",
                    mime_type=material.mime_type,
                    warning=f"语音转写：{result.model}",
                )
            else:
                path = resolve_upload_path(material.file_path)
                if not path.exists():
                    raise ParseError("原始文件不存在，请重新上传。")
                if path.suffix.lower() == ".pdf":
                    parsed, pdf_incomplete, pdf_ocr_pages = await read_pdf_for_index(
                        db, material, job, path, llm
                    )
                else:
                    parsed = await asyncio.to_thread(
                        parse_file, path, material.filename, material.mime_type, deepseek,
                    )

            if pdf_incomplete and material.chunk_count:
                prior_pages = set((await db.scalars(
                    select(Chunk.page).where(Chunk.material_id == material.id).distinct()
                )).all())
                candidate_pages = {number for number, content in parsed.pages if content.strip()}
                if (material.pdf_index_status != "partial" or not prior_pages <= candidate_pages):
                    raise ParseError(f"{parsed.warning} 正在使用上一次发布的索引。")

            if parsed.title.strip():
                material.title = parsed.title.strip()[:255]

            # 稀疏页（扫描页/纯图表页）渲染成图片，留着原页引用。
            # 这样后续需要视觉识别时能直接拿到那一页，不用重解析。
            page_images: dict[int, str] = {}
            rendered_count = 0
            if material.kind == "file" and parsed.pages:
                from app.rag.page_images import find_sparse_pages, render_pages

                sparse = find_sparse_pages(parsed.pages)
                if sparse:
                    src = resolve_upload_path(material.file_path)
                    if src.suffix.lower() == ".pdf" and src.exists():
                        out_dir = UPLOAD_DIR / material.id / "pages"
                        try:
                            rendered = await asyncio.to_thread(
                                render_pages, src, sparse, out_dir
                            )
                            for image in rendered:
                                rel = image.path.relative_to(UPLOAD_DIR)
                                page_images[image.page] = str(rel)
                            rendered_count = len(rendered)
                        except Exception:
                            logger.warning(
                                "render sparse pages failed", exc_info=True
                            )

            # 文字版 PDF 里夹的题图/图表：抽成独立图片，扫描页整页图不算
            page_figures: dict[int, list[str]] = {}
            if material.kind == "file" and parsed.pages:
                src = resolve_upload_path(material.file_path)
                if src.suffix.lower() == ".pdf" and src.exists():
                    from app.rag.page_figures import extract_figures

                    out_dir = UPLOAD_DIR / material.id / "figures"
                    try:
                        page_figures = await asyncio.to_thread(
                            extract_figures, src, out_dir
                        )
                    except Exception:
                        logger.warning(
                            "extract page figures failed", exc_info=True
                        )

            job.progress = 0.3
            job.message = "切分内容"
            await db.commit()

            raw_chunks: list[RawChunk] = []
            if slide_items is not None:
                raw_chunks = [
                    RawChunk(
                        content=item["content"],
                        heading=item["heading"],
                        heading_path=item["heading_path"],
                        page=item.get("page"),
                        time_start=item.get("time_start"),
                        time_end=item.get("time_end"),
                        frame_path=item.get("frame_path", ""),
                    )
                    for item in slide_items
                ]
            elif pdf_incomplete is not None or len(parsed.pages) > 1:
                for page_number, page_text in parsed.pages:
                    for item in chunk_text(
                        page_text, settings.chunk_size, settings.chunk_overlap,
                        preserve_headings=pdf_incomplete is not None,
                    ):
                        raw_chunks.append(
                            RawChunk(
                                content=item.content,
                                heading=item.heading,
                                heading_path=item.heading_path,
                                page=page_number,
                                page_image_path=page_images.get(page_number, ""),
                                figure_paths=page_figures.get(page_number, []),
                            )
                        )
            else:
                single_page = (
                    parsed.pages[0][0] if len(parsed.pages) == 1 else None
                )
                for item in chunk_text(
                    parsed.text, settings.chunk_size, settings.chunk_overlap
                ):
                    raw_chunks.append(
                        RawChunk(
                            content=item.content,
                            heading=item.heading,
                            heading_path=item.heading_path,
                            page=(
                                item.page
                                if item.page is not None
                                else single_page
                            ),
                            figure_paths=(
                                page_figures.get(single_page, [])
                                if single_page
                                else []
                            ),
                        )
                    )

            if not raw_chunks:
                raise ParseError("没有提取到可索引的文本。")

            job.progress = 0.4
            job.message = "生成向量"
            await db.commit()

            embedder = get_embedding_service(llm)
            embeddings: list[list[float]] = []
            for start in range(0, len(raw_chunks), 32):
                batch = raw_chunks[start:start + 32]
                vectors = await embedder.embed([item.content for item in batch])
                if len(vectors) != len(batch) or any(not vector for vector in vectors):
                    raise EmbeddingError("向量服务未返回每个分块的向量。")
                embeddings.extend(vectors)
                job.progress = 0.4 + 0.24 * len(embeddings) / len(raw_chunks)
                job.message = f"生成向量 {len(embeddings)}/{len(raw_chunks)}"
                await db.commit()

            prepared = await load_prepared_points(db)
            point_embeddings: dict[str, list[float]] = {}
            if prepared:
                profiles = [
                    item.profile or item.point.name for item in prepared
                ]
                vectors = await embedder.embed(profiles)
                point_embeddings = {
                    item.point.id: vector
                    for item, vector in zip(prepared, vectors, strict=False)
                }

            job.progress = 0.65
            job.message = "知识点打标"
            await db.commit()

            tagged = [
                TaggedChunk(
                    content=item.content,
                    heading=item.heading,
                    heading_path=item.heading_path,
                    page=item.page,
                    time_start=item.time_start,
                    time_end=item.time_end,
                    frame_path=item.frame_path,
                    page_image_path=item.page_image_path,
                    figure_paths=item.figure_paths,
                    tag=tag_text_multi(
                        item.content,
                        prepared,
                        heading=item.heading_path or item.heading,
                        embedding=vector,
                        point_embeddings=point_embeddings,
                    ),
                )
                for item, vector in zip(raw_chunks, embeddings, strict=True)
            ]

            job.progress = 0.8
            job.message = "写入索引"
            await db.commit()

            if pdf_incomplete is not None:
                material.pdf_index_status = "partial" if pdf_incomplete else "complete"
            count = await replace_chunks(
                db, material, tagged, embeddings, embedder.name
            )

            extraction = {
                "units": 0,
                "skills": 0,
                "new_skills": 0,
                "presentations": 0,
                "proposals": 0,
                "model": "",
                "warning": "",
            }
            if settings.enable_knowledge_extraction and not pdf_incomplete:
                job.progress = 0.9
                job.message = "抽取知识单元并生成演示"
                await db.commit()
                try:
                    extraction = await extract_material_units(
                        db, material.id, llm, preserve_reviewed=True
                    )
                except Exception as exc:
                    logger.exception("knowledge extraction failed")
                    extraction["warning"] = (
                        f"知识抽取失败：{str(exc)[:180]}"
                    )

            question_result = {"questions": 0, "model": "", "warning": ""}
            job.progress = 0.95
            job.message = "识别题目"
            await db.commit()

            async def _question_progress(done: int, total: int) -> None:
                job.progress = 0.95 + 0.04 * (done / max(total, 1))
                job.message = f"识别题目 {done}/{total} 批"
                await db.commit()

            if material.extract_questions and pdf_incomplete:
                question_result["warning"] = "题目提取等待 PDF 页面识别完整。"
            elif material.extract_questions:
                try:
                    question_result = await extract_questions(
                        db, material.id, llm, progress=_question_progress
                    )
                except Exception as exc:
                    logger.exception("question extraction failed")
                    question_result["warning"] = (
                        f"题目识别失败：{str(exc)[:150]}"
                    )

            material.status = "ready"
            material.error = ""
            job.status = "done"
            job.progress = 1.0
            warnings = [
                item
                for item in (parsed.warning, extraction.get("warning", ""), question_result.get("warning", ""))
                if item
            ]
            slide_count = len(slide_items or [])
            job.message = (
                f"已索引 {count} 个分块，抽取 {extraction['units']} 个知识单元。"
                + (
                    f" 生成 {extraction['presentations']} 套全屏演示。"
                    if extraction.get("presentations")
                    else ""
                )
                + (
                    f" 发现 {extraction['proposals']} 个新知识点候选。"
                    if extraction.get("proposals")
                    else ""
                )
                + (f" 视频幻灯片 {slide_count} 页。" if slide_count else "")
                + (
                    f" 识别 {question_result['questions']} 道题目。"
                    if question_result.get("questions")
                    else ""
                )
                + (
                    f" {rendered_count} 页已保留原页图片。"
                    if rendered_count
                    else ""
                )
                + (" " + " ".join(warnings) if warnings else "")
            )
            ocr_pages = drain_ocr_pages() + video_ocr_pages + pdf_ocr_pages
            asr_seconds = drain_asr_seconds()
            summary_prompt, summary_completion = drain_summary_usage()
            try:
                if ocr_pages:
                    await record_service_usage(
                        db,
                        user_id=settings.default_user_id,
                        service="ocr",
                        provider="deepseek",
                        units=ocr_pages,
                        llm=llm,
                    )
                if asr_seconds:
                    await record_service_usage(
                        db,
                        user_id=settings.default_user_id,
                        service="asr",
                        provider="deepseek",
                        units=asr_seconds,
                        llm=llm,
                    )
                if summary_prompt or summary_completion:
                    await record_usage(
                        db,
                        user_id=settings.default_user_id,
                        session_id="",
                        role="video",
                        model=role_model_config(llm, "video").model,
                        prompt_tokens=summary_prompt,
                        completion_tokens=summary_completion,
                        llm=llm,
                        api_base=role_model_config(llm, "video").api_base,
                    )
            except Exception:
                logger.exception("failed to record ingestion usage")

            job.result_json = json.dumps(
                {
                    "chunk_count": count,
                    "video_slides": slide_count,
                    "embedding_model": embedder.name,
                    "knowledge_units": extraction["units"],
                    "knowledge_proposals": extraction.get("proposals", 0),
                    "skills": extraction["skills"],
                    "new_skills": extraction["new_skills"],
                    "extraction_model": extraction.get("model", ""),
                    "warning": parsed.warning,
                    "extraction_warning": extraction.get("warning", ""),
                    "ocr_pages": ocr_pages,
                    "asr_seconds": round(asr_seconds, 1),
                    "questions": question_result.get("questions", 0),
                    "question_warning": question_result.get("warning", ""),
                },
                ensure_ascii=False,
            )
            await db.commit()
        except (ParseError, FetchError, UnsafeUrl, EmbeddingError) as exc:
            await _mark_failed(db, job_id, material_id, str(exc))
        except Exception as exc:
            logger.exception("ingestion job failed")
            await _mark_failed(db, job_id, material_id, str(exc))


async def _mark_failed(
    db: AsyncSession, job_id: str, material_id: str, error: str
) -> None:
    await db.rollback()
    job = await db.get(Job, job_id)
    material = await db.get(Material, material_id)
    if job is not None:
        job.status = "failed"
        job.message = "入库失败"
        job.error = error[:1000]
    if material is not None:
        material.status = "ready" if material.chunk_count or material.detection_status == "ready" else "failed"
        material.error = error[:1000]
    await db.commit()


async def recover_stale_jobs() -> None:
    resume: list[tuple[str, str]] = []
    async with SessionLocal() as db:
        jobs = (await db.scalars(select(Job).where(
            Job.type == "ingest", Job.status.in_(["pending", "processing"])
        ))).all()
        for job in jobs:
            payload = json.loads(job.payload_json)
            material_id = payload.get("material_id")
            material = await db.get(Material, material_id) if material_id else None
            if material and material.filename.lower().endswith(".pdf") and (
                material.doc_kind != "paper_book" or payload.get("index_paper")
            ):
                resume.append((job.id, material.id))
        await db.execute(
            update(Job)
            .where(Job.type.in_(["ingest", "question_extract", "knowledge_extract", "paper_set_extract"]),
                   Job.status.in_(["pending", "processing"]), Job.id.not_in([item[0] for item in resume]))
            .values(status="failed", message="已中断", error="服务重启，请重试。")
        )
        await db.execute(
            update(Material)
            .where(Material.status.in_(["pending", "processing"]), Material.id.not_in([item[1] for item in resume]))
            .values(status="failed", error="服务重启，请重试。")
        )
        await db.commit()
    for job_id, material_id in resume:
        _schedule_ingestion(job_id, material_id)


async def _reserve_material(db: AsyncSession, material_id: str) -> None:
    updated = await db.execute(
        update(Material)
        .where(Material.id == material_id, Material.status.not_in(["pending", "processing"]))
        .values(status="pending", error="")
    )
    if not updated.rowcount:
        raise ParseError("资料正在处理，请稍后再试。")


async def reindex_material(
    db: AsyncSession, material_id: str, request: ReindexRequest | None = None,
) -> Material:
    material = await db.get(Material, material_id)
    if material is None:
        raise ParseError("资料不存在。")
    request = request or ReindexRequest()
    if request.pages is not None and (
        not request.pages or any(page < 1 or page > material.pdf_page_count for page in request.pages)
    ):
        raise ParseError("请选择有效的 PDF 页码。")

    if request.retry_answers and (material.doc_kind != "paper_book" or not material.answer_file_path):
        raise ParseError("这份题本没有已上传的答案 PDF。")
    if request.rematch_answers and (
        material.doc_kind != "paper_book" or material.detection_status != "ready"
        or material.answer_status != "parsed" or not material.answer_map_json
    ):
        raise ParseError("没有可重新匹配的答案识别结果。")
    await _reserve_material(db, material_id)
    if request.rematch_answers or request.retry_answers:
        if not request.rematch_answers:
            material.answer_status = "pending"
        await start_ingestion(db, material_id, answers_only=True)
        return material
    pdf = material.filename.lower().endswith(".pdf")
    index_paper = material.doc_kind == "paper_book" and (
        request.index_paper or request.pages is not None or request.retry_incomplete
    )
    if request.detect_paper:
        if not pdf:
            raise ParseError("只有 PDF 支持套卷识别。")
        material.doc_kind = "paper_book"
    if pdf and not request.detect_paper and (material.doc_kind != "paper_book" or index_paper):
        material.pdf_mode = request.pdf_mode or material.pdf_mode
        material.ocr_engine = request.ocr_engine or material.ocr_engine
        statement = update(MaterialPdfPage).where(MaterialPdfPage.material_id == material_id)
        if request.pages is not None:
            statement = statement.where(MaterialPdfPage.page.in_(request.pages))
        elif request.retry_incomplete:
            statement = statement.where(MaterialPdfPage.status.in_(INCOMPLETE))
        await db.execute(statement.values(version=""))
    await start_ingestion(db, material_id, index_paper=index_paper and not request.detect_paper)
    return material


async def _apply_book_answers(db: AsyncSession, material: Material) -> int:
    rows = list((await db.scalars(select(PaperSet).where(PaperSet.material_id == material.id))).all())
    answers = match_answer_sections(
        load_answer_map(material.answer_map_json), [row.title for row in rows],
    )
    updated = 0
    for row in rows:
        mapped = answers.get(row.title, {})
        if not mapped:
            continue
        # Keep explicit corrections already made in the library.
        merged = {**exclude_unconfirmed_trailing_answer(mapped), **load_set_answers(row.answer_json)}
        row.answer_json = json.dumps(merged, ensure_ascii=False)
        row.answer_count = len(merged)
        issues = {
            number: item for number, item in json.loads(row.answer_issues_json or "{}").items()
            if int(number) not in merged
        }
        for number in sorted(missing_answer_numbers(merged)):
            issues.setdefault(str(number), {"reason": "答案册中尚未核对到答案。", "page": None})
        row.answer_issues_json = json.dumps(issues, ensure_ascii=False)
        row.expected_count = max(row.expected_count, len(merged) + len(issues))
        updated += 1
    if not updated:
        raise ParseError("答案册没有匹配到已识别的套卷，请核对章节。")
    return updated


async def attach_answer_pdf(db: AsyncSession, material_id: str, file: UploadFile) -> Material:
    material = await db.get(Material, material_id)
    if material is None or material.doc_kind != "paper_book":
        raise ParseError("没有找到对应的 PDF 题本。")
    filename = sanitize_filename(file.filename or "")
    if Path(filename).suffix.lower() != ".pdf":
        raise ParseError("答案目前只支持 PDF。")
    await _reserve_material(db, material_id)
    path = UPLOAD_DIR / material.id / "answers" / uuid.uuid4().hex / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    try:
        with path.open("wb") as handle:
            while data := await file.read(1024 * 1024):
                size += len(data)
                if size > get_settings().max_upload_bytes:
                    raise ParseError("答案文件超过大小上限。")
                await asyncio.to_thread(handle.write, data)
        if not size:
            raise ParseError("答案文件为空。")
        answers = await asyncio.to_thread(parse_answer_pdf, path)
    except Exception as exc:
        await asyncio.to_thread(shutil.rmtree, path.parent, True)
        raise ParseError(f"答案 PDF 上传失败：{exc}") from exc
    material.answer_file_path = str(path.relative_to(DATA_DIR))
    material.answer_filename = filename
    material.answer_map_json = dump_answer_map(answers) if answers else ""
    material.answer_section_count = len(answers)
    material.answer_status = "parsed" if answers else "pending"
    await start_ingestion(db, material.id, answers_only=True)
    return material


async def delete_material(db: AsyncSession, material_id: str) -> bool:
    material = await db.get(Material, material_id)
    if material is None:
        return False

    if material.status in {"pending", "processing"}:
        raise ParseError("资料正在处理，请稍后再试。")

    questions = select(Question.id).where(Question.material_id == material_id)
    if (
        await db.scalar(select(ExamQuestion.id).where(ExamQuestion.question_id.in_(questions)).limit(1))
        or await db.scalar(select(Answer.id).where(Answer.question_id.in_(questions)).limit(1))
    ):
        raise ParseError("这份资料仍被试卷引用，请先处理相关试卷。")
    await db.execute(update(Question).where(Question.material_id == material_id).values(quality_status="archived"))
    await db.execute(delete(Chunk).where(Chunk.material_id == material_id))
    await db.execute(
        delete(KnowledgeUnit).where(KnowledgeUnit.material_id == material_id)
    )
    await db.delete(material)
    await db.commit()

    folder = UPLOAD_DIR / material_id
    if folder.exists():
        await asyncio.to_thread(shutil.rmtree, folder, True)
    clear_frames(material_id)
    return True


async def latest_job_for_material(db: AsyncSession, material_id: str) -> Job | None:
    result = await db.execute(
        select(Job)
        .where(Job.type == "ingest", Job.payload_json.contains(material_id))
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
