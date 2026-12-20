"""Business tools exposed to DeepSeek Harness for fallback tasks.

The MCP server in :mod:`app.services.dsh_mcp_server` dispatches tool calls to
these functions. They use the same database and validation rules as the HTTP
API so changes made by Harness are visible everywhere in the app.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR
from app.db.models import Chunk, Job, Material, MaterialPdfPage, PaperSet, Question
from app.rag.ocr import ocr_image
from app.services.answer_key import (
    _numbered_practice_key,
    find_answer_pdf_page,
    load_set_answers,
    missing_answer_numbers,
)
from app.services.favorite_knowledge import (
    FavoriteKnowledgeError,
)
from app.services.favorite_knowledge import (
    save_favorite as store_favorite,
)
from app.services.paper_set_answers import PaperAnswerError
from app.services.paper_set_answers import save_paper_set_answers as store_answers
from app.services.paper_set_pdf import original_pdf_path
from app.services.question_context import context_payload, load_question_contexts
from app.services.question_identity import QuestionRevisionConflict, question_is_referenced
from app.services.question_review import (
    QuestionReviewError,
    answer_display,
    apply_question_update,
    crop_question_image,
    lookup_question_answer,
    review_reason,
)
from app.services.question_review import (
    inspect_question_image as inspect_image,
)
from app.services.question_review import (
    repair_question_context as repair_context,
)
from app.services.question_review import (
    save_question_context as store_question_context,
)

logger = logging.getLogger(__name__)

MAX_PAGE_CHARS = 12000
MAX_PAGES_PER_READ = 16

_TAG = re.compile(r"<[^<>]{0,200}>")
_BBOX = re.compile(r"\[\[\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\]\]")
_LAYOUT_LABEL = re.compile(r"(?im)^\s*(?:header|text|image|figure|table)\s+")


class DshToolError(ValueError):
    """A tool call was invalid or could not be completed."""


def _compact(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "").casefold()
    return re.sub(r"[\W_]+", "", value)


def _clean_page_text(text: str) -> str:
    cleaned = _TAG.sub(" ", text or "")
    cleaned = _BBOX.sub(" ", cleaned)
    cleaned = _LAYOUT_LABEL.sub("", cleaned)
    cleaned = re.sub(r"[ \t　]+", " ", cleaned)
    cleaned = re.sub(r"\n\s*\n+", "\n", cleaned)
    return cleaned.strip()


def _json_object(raw: str) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _issues(row: PaperSet) -> list[dict]:
    data = _json_object(row.answer_issues_json)
    items: list[dict] = []
    for key, item in data.items():
        if not str(key).isdigit():
            continue
        item = item if isinstance(item, dict) else {}
        page = item.get("page")
        items.append({
            "question_no": int(key),
            "reason": str(item.get("reason") or "待核对"),
            "suggested_page": page if type(page) is int and page > 0 else None,
        })
    items.sort(key=lambda entry: entry["question_no"])
    return items


def _answers_map(row: PaperSet) -> dict[str, str]:
    return {
        str(number): letter
        for number, letter in sorted(load_set_answers(row.answer_json).items())
    }


def _pending_numbers(row: PaperSet, issues: list[dict] | None = None) -> list[int]:
    answers = load_set_answers(row.answer_json)
    marked = {item["question_no"] for item in (issues if issues is not None else _issues(row))}
    return sorted(marked | missing_answer_numbers(answers))


def _evidence_map(row: PaperSet) -> dict[str, dict]:
    data = _json_object(row.answer_evidence_json)
    result: dict[str, dict] = {}
    for key, item in data.items():
        if not str(key).isdigit() or not isinstance(item, dict):
            continue
        result[str(int(key))] = {
            "page": item.get("page"),
            "explanation_page": item.get("explanation_page"),
            "authoritative": bool(item.get("authoritative")),
        }
    return result


def _error_text(exc: Exception) -> str:
    text = str(exc).strip()
    return text[:300] if text else type(exc).__name__


async def _issue_summary(db: AsyncSession, material_id: str) -> dict:
    sets = (
        await db.scalars(select(PaperSet).where(PaperSet.material_id == material_id))
    ).all()
    with_issues = 0
    total = 0
    for row in sets:
        pending = _pending_numbers(row)
        if pending:
            with_issues += 1
            total += len(pending)
    pending_questions = await db.scalar(
        select(func.count())
        .select_from(Question)
        .where(
            Question.material_id == material_id,
            Question.quality_status == "needs_review",
        )
    )
    return {
        "paper_set_count": len(sets),
        "sets_with_answer_issues": with_issues,
        "pending_answer_count": total,
        "pending_review_questions": int(pending_questions or 0),
    }


def _normalize_pages(pages: Any, total: int, *, limit: int = MAX_PAGES_PER_READ) -> list[int]:
    if not isinstance(pages, list) or not pages:
        raise DshToolError("pages 必须是非空的页码数组。")
    normalized: list[int] = []
    for value in pages:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise DshToolError(f"页码不合法：{value}") from exc
        if total and not 1 <= number <= total:
            raise DshToolError(f"页码 {number} 超出范围（1-{total}）。")
        if number <= 0:
            raise DshToolError(f"页码不合法：{value}")
        if number not in normalized:
            normalized.append(number)
    if len(normalized) > limit:
        raise DshToolError(f"一次最多读取 {limit} 页，请分批调用。")
    return normalized


async def _get_material(db: AsyncSession, material_id: str) -> Material:
    material = await db.get(Material, str(material_id or ""))
    if material is None:
        raise DshToolError(f"资料不存在：{material_id}")
    return material


def _answer_pdf_path(material: Material) -> Path:
    if not material.answer_file_path:
        raise DshToolError("这份资料没有上传答案册 PDF。")
    root = (UPLOAD_DIR / material.id / "answers").resolve()
    path = (DATA_DIR / material.answer_file_path).resolve()
    if root not in path.parents or not path.is_file():
        raise DshToolError("答案册 PDF 文件不存在。")
    return path


def _pdf_page_count(path: Path) -> int:
    with pymupdf.open(path) as document:
        return document.page_count


def _native_page_text(path: Path, page: int) -> str:
    with pymupdf.open(path) as document:
        if not 1 <= page <= document.page_count:
            return ""
        return document[page - 1].get_text(sort=True).strip()


def _render_page_image(path: Path, page: int, target: Path, max_edge: int = 1600) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(path) as document:
        if not 1 <= page <= document.page_count:
            raise DshToolError(f"页码 {page} 超出范围（1-{document.page_count}）。")
        document_page = document[page - 1]
        zoom = min(3.0, max_edge / max(document_page.rect.width, document_page.rect.height))
        document_page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(
            target, jpg_quality=84
        )


async def _ocr_pdf_page(
    db: AsyncSession,
    path: Path,
    page: int,
    cache_dir: Path,
    *,
    max_edge: int = 1600,
) -> tuple[str, str]:
    native = await asyncio.to_thread(_native_page_text, path, page)
    if native:
        return native, ""
    cache_dir.mkdir(parents=True, exist_ok=True)
    text_cache = cache_dir / f"page-{page:04d}.txt"
    if text_cache.is_file():
        cached = text_cache.read_text(encoding="utf-8").strip()
        if cached:
            return cached, ""
    image = cache_dir / f"page-{page:04d}.jpg"
    try:
        await asyncio.to_thread(_render_page_image, path, page, image, max_edge)
    except DshToolError:
        raise
    except Exception as exc:  # noqa: BLE001 - report OCR failure to the model
        return "", f"渲染 PDF 第 {page} 页失败：{_error_text(exc)}"
    text, warning = await asyncio.to_thread(ocr_image, image)
    if not text.strip():
        deepseek_config = await _deepseek_config(db)
        if deepseek_config is not None:
            try:
                from app.services.deepseek_tools import ocr_file

                recognized = await ocr_file(
                    deepseek_config, image, purpose="text_recognition"
                )
                text = "\n".join(item.text for item in recognized).strip()
                if text:
                    warning = ""
            except Exception as exc:  # noqa: BLE001 - keep the local warning
                logger.warning("Harness answer page %s OCR fallback failed: %s", page, type(exc).__name__)
    if text.strip():
        try:
            text_cache.write_text(text, encoding="utf-8")
        except OSError:
            pass
    return text.strip(), warning


async def _deepseek_config(db: AsyncSession):
    from app.services.deepseek_tools import resolve_config
    from app.services.settings_service import load_llm_settings

    llm = await load_llm_settings(db)
    config = resolve_config(llm)
    return config if config.ready else None


async def list_materials(
    db: AsyncSession, query: str = "", limit: int = 10, status: str = ""
) -> dict:
    try:
        limit = max(1, min(int(limit or 10), 20))
    except (TypeError, ValueError):
        limit = 10
    rows = list(
        (await db.scalars(select(Material).order_by(Material.updated_at.desc()).limit(300))).all()
    )
    normalized_query = _compact(query)
    if normalized_query:
        matches = [row for row in rows if normalized_query in _compact(row.title)]
        if not matches:
            matches = [
                row for row in rows
                if _compact(row.title) and _compact(row.title) in normalized_query
            ]
        if not matches:
            tokens = [
                token for token in re.split(r"[\W_]+", unicodedata.normalize("NFKC", query))
                if len(token) >= 2
            ]
            scored: list[tuple[int, int, Material]] = []
            for row in rows:
                title = _compact(row.title)
                score = sum(len(_compact(token)) for token in tokens if _compact(token) in title)
                if score:
                    scored.append((score, len(row.title or ""), row))
            scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
            matches = [row for _, _, row in scored]
    else:
        matches = rows
    if status:
        matches = [row for row in matches if row.status == status]

    selected = matches[:limit]
    materials = []
    for row in selected:
        summary = await _issue_summary(db, row.id)
        materials.append({
            "material_id": row.id,
            "title": row.title,
            "kind": row.kind,
            "status": row.status,
            "subject": row.subject,
            "module": row.module,
            "chunk_count": row.chunk_count,
            "has_search_index": row.chunk_count > 0,
            "doc_kind": row.doc_kind,
            "pdf_pages": row.pdf_page_count,
            "pdf_mode": row.pdf_mode,
            "ocr_engine": row.ocr_engine,
            "pdf_index_status": row.pdf_index_status,
            "detection_status": row.detection_status,
            "answer_status": row.answer_status,
            "answer_filename": row.answer_filename,
            "error": row.error,
            "source_url": row.source_url,
            **summary,
        })
    result: dict[str, Any] = {"materials": materials, "count": len(materials)}
    if normalized_query and not selected:
        result["recent_titles"] = [
            {"material_id": row.id, "title": row.title} for row in rows[:5]
        ]
        result["message"] = "没有找到标题匹配的资料，可以换用更短的关键词。"
    return result


def _chunk_citation(hit: dict) -> str:
    title = hit.get("material_title") or "资料"
    start = hit.get("time_start")
    if start is not None:
        suffix = f"{int(start) // 60:02d}:{int(start) % 60:02d}"
        end = hit.get("time_end")
        if end is not None:
            suffix += f"–{int(end) // 60:02d}:{int(end) % 60:02d}"
        return f"《{title}》{suffix}"
    page = hit.get("page")
    return f"《{title}》" + (f"第 {page} 页" if page else "")


async def search_material_chunks(
    db: AsyncSession,
    query: str,
    material_id: str = "",
    material_ids: list[str] | None = None,
    top_k: int = 8,
) -> dict:
    text = str(query or "").strip()
    if not text:
        raise DshToolError("请输入检索关键词。")
    try:
        limit = max(1, min(int(top_k or 8), 20))
    except (TypeError, ValueError):
        limit = 8
    requested: list[str] = []
    single = str(material_id or "").strip()
    if single:
        requested.append(single)
    raw_ids: list[Any] = []
    if isinstance(material_ids, str):
        raw_ids = [material_ids]
    elif isinstance(material_ids, (list, tuple)):
        raw_ids = list(material_ids)
    for item in raw_ids:
        value = str(item or "").strip()
        if value and value not in requested:
            requested.append(value)
    requested = requested[:10]
    materials: list[Material] = []
    for mid in requested:
        row = await db.get(Material, mid)
        if row is None:
            raise DshToolError(f"资料不存在：{mid}")
        materials.append(row)

    from app.rag.embeddings import get_embedding_service
    from app.rag.index import search_chunks
    from app.services.settings_service import load_llm_settings

    llm = await load_llm_settings(db)
    embedder = get_embedding_service(llm)
    hits = await search_chunks(
        db,
        text,
        embedder,
        top_k=limit,
        material_ids=[row.id for row in materials] or None,
        content_limit=1200,
    )
    chunks = []
    for hit in hits:
        item: dict[str, Any] = {
            "material_id": hit.get("material_id", ""),
            "material_title": hit.get("material_title", ""),
            "page": hit.get("page"),
            "heading": hit.get("heading", ""),
            "heading_path": hit.get("heading_path", ""),
            "content": hit.get("content", ""),
            "score": hit.get("score", 0),
        }
        if hit.get("time_start") is not None:
            item["time_start"] = hit.get("time_start")
            item["time_end"] = hit.get("time_end")
        chunks.append(item)
    message = (
        f"找到 {len(chunks)} 条相关片段，需要整页原文可调用 read_material_pages。"
        if chunks
        else "资料中没有检索到相关内容，可以换关键词或读取指定页。"
    )
    return {
        "query": text,
        "materials": [
            {"material_id": row.id, "title": row.title, "status": row.status}
            for row in materials
        ],
        "chunks": chunks,
        "citations": [_chunk_citation(hit) for hit in hits],
        "count": len(chunks),
        "message": message,
    }


async def get_material_overview(db: AsyncSession, material_id: str) -> dict:
    material = await _get_material(db, material_id)
    sets = list(
        (
            await db.scalars(
                select(PaperSet)
                .where(PaperSet.material_id == material.id)
                .order_by(PaperSet.order_index)
            )
        ).all()
    )
    paper_sets = []
    sets_with_issues = 0
    pending_total = 0
    for row in sets:
        issues = _issues(row)
        pending = _pending_numbers(row, issues)
        if pending:
            sets_with_issues += 1
            pending_total += len(pending)
        paper_sets.append({
            "set_id": row.id,
            "title": row.title,
            "order_index": row.order_index,
            "start_page": row.start_page,
            "end_page": row.end_page,
            "expected_count": row.expected_count,
            "question_count": row.question_count,
            "answer_count": row.answer_count,
            "status": row.status,
            "exam_id": row.exam_id,
            "pending_answer_numbers": pending,
            "answer_issues": issues,
            "answers": _answers_map(row),
        })
    page_rows = list(
        (
            await db.scalars(
                select(MaterialPdfPage)
                .where(MaterialPdfPage.material_id == material.id)
                .order_by(MaterialPdfPage.page)
            )
        ).all()
    )
    page_status_counts = Counter(row.status for row in page_rows)
    incomplete_pages = [
        {
            "page": row.page,
            "status": row.status,
            "method": row.method,
            "warning": row.warning,
        }
        for row in page_rows
        if row.status not in {"ready", "blank"}
    ]
    indexed_pages = await db.scalar(
        select(func.count(func.distinct(Chunk.page))).where(
            Chunk.material_id == material.id
        )
    )
    latest_job = await db.scalar(
        select(Job)
        .where(Job.type == "ingest", Job.payload_json.contains(material.id))
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    return {
        "material_id": material.id,
        "title": material.title,
        "status": material.status,
        "doc_kind": material.doc_kind,
        "pdf_pages": material.pdf_page_count,
        "pdf_mode": material.pdf_mode,
        "ocr_engine": material.ocr_engine,
        "pdf_index_status": material.pdf_index_status,
        "detection_status": material.detection_status,
        "answer_status": material.answer_status,
        "answer_filename": material.answer_filename,
        "answer_section_count": material.answer_section_count,
        "extract_questions": material.extract_questions,
        "page_status_counts": dict(page_status_counts),
        "incomplete_pages": incomplete_pages[:30],
        "incomplete_page_count": len(incomplete_pages),
        "indexed_pages": int(indexed_pages or 0),
        "latest_ingestion": {
            "job_id": latest_job.id,
            "status": latest_job.status,
            "progress": latest_job.progress,
            "message": latest_job.message,
            "error": latest_job.error,
        } if latest_job else None,
        "paper_set_count": len(paper_sets),
        "sets_with_answer_issues": sets_with_issues,
        "pending_answer_total": pending_total,
        "pending_review_questions": int(
            await db.scalar(
                select(func.count())
                .select_from(Question)
                .where(
                    Question.material_id == material.id,
                    Question.quality_status == "needs_review",
                )
            )
            or 0
        ),
        "paper_sets": paper_sets,
    }


def _paper_set_review_items(row: PaperSet) -> tuple[list[dict], int]:
    raw = _json_object(row.raw_json)
    errors = raw.get("verification_errors")
    if not isinstance(errors, dict):
        errors = {}
    questions = raw.get("questions")
    if not isinstance(questions, list):
        questions = []
    items: list[dict] = []
    seen: set[int] = set()
    for question in questions:
        if not isinstance(question, dict):
            continue
        number = question.get("no")
        if type(number) is not int or number <= 0 or number in seen:
            continue
        seen.add(number)
        reason = errors.get(str(number))
        if not isinstance(reason, str) or not reason:
            continue
        regions = question.get("regions")
        first = regions[0] if isinstance(regions, list) and regions else None
        page = first.get("pdf_page") if isinstance(first, dict) else None
        if type(page) is not int or not row.start_page <= page <= row.end_page:
            page = None
        items.append({
            "question_no": number,
            "reason": reason,
            "suggested_page": page,
        })
    for key in errors:
        if str(key).isdigit() and int(key) not in seen:
            items.append({
                "question_no": int(key),
                "reason": "原题尚未识别或裁图未通过",
                "suggested_page": None,
            })
    items.sort(key=lambda item: item["question_no"])
    verified = raw.get("verified_question_ids")
    verified_count = len(verified) if isinstance(verified, list) else 0
    return items, verified_count


async def get_paper_set_detail(db: AsyncSession, set_id: str) -> dict:
    row = await db.get(PaperSet, str(set_id or ""))
    if row is None:
        raise DshToolError(f"套卷不存在：{set_id}")
    material = await db.get(Material, row.material_id)
    issues = _issues(row)
    review_items, verified_count = _paper_set_review_items(row)
    return {
        "material_id": row.material_id,
        "material_title": material.title if material else "",
        "set_id": row.id,
        "title": row.title,
        "order_index": row.order_index,
        "start_page": row.start_page,
        "end_page": row.end_page,
        "expected_count": row.expected_count,
        "question_count": row.question_count,
        "answer_count": row.answer_count,
        "status": row.status,
        "exam_id": row.exam_id,
        "answers": _answers_map(row),
        "pending_answer_numbers": _pending_numbers(row, issues),
        "answer_issues": issues,
        "answer_evidence": _evidence_map(row),
        "review_items": review_items,
        "verified_question_count": verified_count,
        "has_answer_pdf": bool(material and material.answer_file_path),
        "answer_filename": material.answer_filename if material else "",
    }


async def read_material_pages(db: AsyncSession, material_id: str, pages: list[int]) -> dict:
    material = await _get_material(db, material_id)
    normalized = _normalize_pages(pages, material.pdf_page_count)
    rows = {
        row.page: row
        for row in (
            await db.scalars(
                select(MaterialPdfPage).where(
                    MaterialPdfPage.material_id == material.id,
                    MaterialPdfPage.page.in_(normalized),
                )
            )
        ).all()
    }
    path = original_pdf_path(material)
    blocks = []
    truncated = False
    for page in normalized:
        row = rows.get(page)
        raw = (
            (row.index_text or row.recognized_text or row.native_text) if row else ""
        )
        text = _clean_page_text(raw)
        warning = row.warning if row else ""
        if not text and path is not None:
            text, warning = await _ocr_pdf_page(
                db, path, page, UPLOAD_DIR / material.id / "page_ocr"
            )
        if len(text) > MAX_PAGE_CHARS:
            text = text[:MAX_PAGE_CHARS]
            truncated = True
        blocks.append({
            "page": page,
            "status": row.status if row else "missing",
            "method": row.method if row else "",
            "warning": warning if isinstance(warning, str) else "",
            "text": text,
        })
    return {
        "material_id": material.id,
        "title": material.title,
        "pdf_pages": material.pdf_page_count,
        "pages": blocks,
        "truncated": truncated,
    }


def _load_locations(path: Path) -> list[tuple[str, int, list[int]]] | None:
    cache = path.with_suffix(".locations.json")
    if not cache.is_file():
        return None
    try:
        raw = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, list):
        return None
    entries = []
    for item in raw:
        if (
            isinstance(item, list) and len(item) == 3
            and isinstance(item[1], int) and isinstance(item[2], list)
        ):
            entries.append((str(item[0]), item[1], [int(n) for n in item[2] if str(n).isdigit()]))
    return entries


def _section_matches(entries: list[tuple[str, int, list[int]]], title: str):
    key = _numbered_practice_key(title)
    return [
        (name, page, numbers) for name, page, numbers in entries
        if _numbered_practice_key(name) == key
    ]


async def locate_answer_book_pages(
    db: AsyncSession,
    material_id: str,
    set_title: str,
    question_numbers: list[int] | None = None,
) -> dict:
    material = await _get_material(db, material_id)
    path = _answer_pdf_path(material)
    page_count = await asyncio.to_thread(_pdf_page_count, path)
    numbers: list[int] = []
    for value in question_numbers or []:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in numbers:
            numbers.append(number)

    entries = _load_locations(path)
    if entries is None:
        titles = list(
            await db.scalars(select(PaperSet.title).where(PaperSet.material_id == material.id))
        )
        await asyncio.to_thread(
            find_answer_pdf_page, path, set_title, titles,
            numbers[0] if numbers else None,
        )
        entries = _load_locations(path) or []
    matches = _section_matches(entries, set_title)
    if not matches:
        return {
            "material_id": material.id,
            "set_title": set_title,
            "answer_pdf_pages": page_count,
            "found": False,
            "section_pages": [],
            "pages": [],
            "by_question": {},
            "message": "答案册中未定位到这套卷的页码，可换用完整标题，或用 read_answer_book_pages 直接读取答案册页码。",
        }
    section_pages = sorted({page for _, page, _ in matches})
    content_pages = sorted({page for _, page, printed in matches if printed})
    selected: list[int] = []
    by_question: dict[str, list[int]] = {}
    if numbers:
        for number in numbers:
            candidates = [
                (abs(number - printed), printed > number, page)
                for _, page, printed_numbers in matches for printed in printed_numbers
            ]
            if candidates:
                page = min(candidates)[2]
                pages = [page]
                if page + 1 <= page_count:
                    pages.append(page + 1)
            else:
                pages = section_pages[:1]
            by_question[str(number)] = pages
            for page in pages:
                if page not in selected:
                    selected.append(page)
    else:
        selected = (content_pages or section_pages)[:4]
    return {
        "material_id": material.id,
        "set_title": set_title,
        "answer_pdf_pages": page_count,
        "found": True,
        "section_pages": section_pages,
        "pages": selected,
        "by_question": by_question,
    }


async def read_answer_book_pages(
    db: AsyncSession, material_id: str, pages: list[int]
) -> dict:
    material = await _get_material(db, material_id)
    path = _answer_pdf_path(material)
    page_count = await asyncio.to_thread(_pdf_page_count, path)
    normalized = _normalize_pages(pages, page_count)
    cache_dir = UPLOAD_DIR / material.id / "answer_ocr"
    blocks = []
    for page in normalized:
        text, warning = await _ocr_pdf_page(db, path, page, cache_dir)
        blocks.append({"page": page, "text": text[:MAX_PAGE_CHARS], "warning": warning})
    return {
        "material_id": material.id,
        "title": material.title,
        "answer_filename": material.answer_filename,
        "answer_pdf_pages": page_count,
        "pages": blocks,
    }


async def read_answer_book_for_set(
    db: AsyncSession,
    material_id: str,
    set_title: str,
    question_numbers: list[int] | None = None,
) -> dict:
    located = await locate_answer_book_pages(
        db, material_id, set_title, question_numbers
    )
    if not located["found"]:
        return located
    pages = located["pages"]
    note = ""
    if len(pages) > MAX_PAGES_PER_READ:
        pages = pages[:MAX_PAGES_PER_READ]
        note = f"相关页超过 {MAX_PAGES_PER_READ} 页，本次只读取了前 {MAX_PAGES_PER_READ} 页；其余页可用 read_answer_book_pages 按需读取。"
    read = await read_answer_book_pages(db, material_id, pages)
    return {
        "material_id": material_id,
        "set_title": set_title,
        "answer_pdf_pages": located["answer_pdf_pages"],
        "section_pages": located["section_pages"],
        "pages_read": pages,
        "by_question": located["by_question"],
        "blocks": read["pages"],
        "note": note,
    }


async def save_favorite_knowledge(
    db: AsyncSession,
    content: str,
    title: str = "",
    source: str = "agent",
) -> dict:
    user_id = os.getenv("KAOGONG_DSH_USER_ID", "local-user").strip() or "local-user"
    try:
        row, created = await store_favorite(
            db,
            content=content,
            title=title,
            source=source or "agent",
            user_id=user_id,
        )
    except FavoriteKnowledgeError as exc:
        raise DshToolError(str(exc)) from exc
    return {
        "status": "success",
        "favorite_id": row.id,
        "title": row.title,
        "duplicate": not created,
        "message": (
            f"已收藏知识「{row.title}」到收藏知识。"
            if created
            else f"「{row.title}」已经在收藏知识里了。"
        ),
    }


async def save_answers(
    db: AsyncSession,
    set_id: str,
    answers: dict[str, str],
    evidence: dict[str, dict] | None = None,
) -> dict:
    if not isinstance(answers, dict) or not answers:
        raise DshToolError("answers 不能为空，格式为 {题号: 答案字母}，例如 {\"6\": \"C\"}。")
    if evidence is not None and not isinstance(evidence, dict):
        raise DshToolError("evidence 格式应为 {题号: {page: 答案册页码}}。")
    row = await db.get(PaperSet, str(set_id or ""))
    if row is None:
        raise DshToolError(f"套卷不存在：{set_id}")
    merged = {
        str(number): letter for number, letter in load_set_answers(row.answer_json).items()
    }
    merged.update({str(key): str(value) for key, value in answers.items()})
    try:
        await store_answers(db, set_id, merged, evidence=evidence)
    except PaperAnswerError as exc:
        raise DshToolError(str(exc)) from exc
    except QuestionRevisionConflict as exc:
        raise DshToolError(f"题目修订冲突，请刷新后重试：{exc}") from exc
    detail = await get_paper_set_detail(db, set_id)
    saved = sorted({int(key) for key in answers if str(key).isdigit()})
    detail["saved_question_numbers"] = saved
    detail["message"] = f"已保存 {len(saved)} 道题的答案，待核对题号：{detail['pending_answer_numbers'] or '无'}。"
    return detail


def _json_list(raw: str) -> list:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


async def _question_detail(db: AsyncSession, row: Question) -> dict:
    contexts = await load_question_contexts(db, [row])
    context = context_payload(row, contexts)
    material = await db.get(Material, row.material_id) if row.material_id else None
    paper_set = await db.get(PaperSet, row.paper_set_id) if row.paper_set_id else None
    return {
        "question_id": row.id,
        "type": row.type,
        "subject": row.subject,
        "module": row.module,
        "knowledge_point_name": row.knowledge_point_name,
        "stem": row.stem,
        "options": _json_list(row.options_json),
        "answer": answer_display(row),
        "explanation": row.explanation,
        "difficulty": row.difficulty,
        "source": row.source,
        "quality_status": row.quality_status,
        "review_reason": review_reason(row),
        "context_review": context["context_review"],
        "context_text": context["context_text"],
        "source_pages": context["source_pages"],
        "material_id": row.material_id,
        "material_title": material.title if material else "",
        "paper_set_id": row.paper_set_id,
        "paper_set_title": paper_set.title if paper_set else "",
        "source_page": row.source_page,
        "question_no": row.question_no,
        "tags": _json_list(row.tags_json),
        "crop_bbox": _json_list(row.crop_bbox_json),
        "has_image": bool(row.image_path),
        "has_crop_bbox": bool(row.crop_bbox_json),
        "has_page_image": bool(
            row.image_page_path or (row.material_id and row.source_page)
        ),
        "material_image_count": len(_json_list(row.material_images_json)),
        "referenced_by_exam": await question_is_referenced(db, row.id),
    }


async def list_review_questions(
    db: AsyncSession,
    material_id: str = "",
    module: str = "",
    source: str = "",
    reason: str = "",
    limit: int = 20,
    offset: int = 0,
) -> dict:
    try:
        limit = max(1, min(int(limit or 20), 50))
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        limit, offset = 20, 0
    statement = select(Question).where(Question.quality_status == "needs_review")
    if material_id:
        statement = statement.where(Question.material_id == material_id)
    if module:
        statement = statement.where(Question.module == module)
    if source:
        statement = statement.where(Question.source == source)
    rows = list((await db.scalars(statement)).all())
    reason_filter = str(reason or "").strip()
    counts: Counter[str] = Counter()
    matched: list[tuple[Question, str]] = []
    for row in rows:
        why = review_reason(row) or "待核对"
        counts[why] += 1
        if reason_filter and reason_filter not in why:
            continue
        matched.append((row, why))
    matched.sort(key=lambda item: (
        item[0].material_id, item[0].source_page, item[0].question_no, item[0].id,
    ))
    selected = matched[offset:offset + limit]
    material_ids = {row.material_id for row, _ in selected if row.material_id}
    set_ids = {row.paper_set_id for row, _ in selected if row.paper_set_id}
    materials = {
        row.id: row.title
        for row in (
            await db.scalars(select(Material).where(Material.id.in_(material_ids)))
        ).all()
    } if material_ids else {}
    paper_sets = {
        row.id: row.title
        for row in (
            await db.scalars(select(PaperSet).where(PaperSet.id.in_(set_ids)))
        ).all()
    } if set_ids else {}
    items = [
        {
            "question_id": row.id,
            "source": row.source,
            "module": row.module,
            "material_id": row.material_id,
            "material_title": materials.get(row.material_id, ""),
            "paper_set_id": row.paper_set_id,
            "paper_set_title": paper_sets.get(row.paper_set_id, ""),
            "source_page": row.source_page,
            "question_no": row.question_no,
            "review_reason": why,
            "has_answer": bool(answer_display(row)),
            "has_image": bool(row.image_path),
            "has_crop_bbox": bool(row.crop_bbox_json),
            "stem_preview": row.stem[:120].replace("\n", " "),
        }
        for row, why in selected
    ]
    return {
        "total_pending": len(rows),
        "total_matched": len(matched),
        "offset": offset,
        "limit": limit,
        "reason_counts": dict(counts.most_common()),
        "items": items,
    }


async def get_question_detail(db: AsyncSession, question_id: str) -> dict:
    row = await db.get(Question, str(question_id or ""))
    if row is None:
        raise DshToolError(f"题目不存在：{question_id}")
    return await _question_detail(db, row)


async def lookup_question_answers(db: AsyncSession, question_ids: list[str]) -> dict:
    if not isinstance(question_ids, list) or not question_ids:
        raise DshToolError("question_ids 必须是非空数组。")
    if len(question_ids) > 100:
        raise DshToolError("一次最多查找 100 道题，请分批调用。")
    results = []
    for value in question_ids:
        question_id = str(value or "")
        row = await db.get(Question, question_id)
        if row is None:
            results.append({
                "question_id": question_id,
                "found": False,
                "reason": "题目不存在。",
            })
            continue
        results.append(await lookup_question_answer(db, row))
    return {
        "results": results,
        "found_count": sum(1 for item in results if item.get("found")),
    }


_ALLOWED_REVIEW_FIELDS = {
    "type", "subject", "module", "stem", "options", "answer",
    "explanation", "difficulty", "tags", "review_approved",
}


async def review_question(db: AsyncSession, question_id: str, **fields) -> dict:
    question_id = str(question_id or "")
    unknown = set(fields) - _ALLOWED_REVIEW_FIELDS
    if unknown:
        raise DshToolError(f"不支持的字段：{', '.join(sorted(unknown))}")
    data = dict(fields)
    data.setdefault("review_approved", True)
    try:
        row, changed = await apply_question_update(db, question_id, data, commit=True)
    except QuestionReviewError as exc:
        raise DshToolError(str(exc)) from exc
    detail = await _question_detail(db, row)
    detail["changed"] = changed
    detail["message"] = (
        "已保存并复核通过，题目已移入可练。"
        if detail["quality_status"] == "approved"
        else "已保存，题目仍需复核。"
    )
    return detail


async def review_questions_batch(
    db: AsyncSession, items: list[dict], dry_run: bool = False
) -> dict:
    if not isinstance(items, list) or not items:
        raise DshToolError("items 必须是非空数组。")
    if len(items) > 50:
        raise DshToolError("一次最多复核 50 道题，请分批调用。")
    results: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            results.append({"ok": False, "error": "列表项必须是对象。"})
            continue
        question_id = str(item.get("question_id") or "")
        if not question_id:
            results.append({"ok": False, "error": "缺少 question_id。"})
            continue
        payload = {
            key: value for key, value in item.items() if key != "question_id"
        }
        unknown = set(payload) - _ALLOWED_REVIEW_FIELDS
        if unknown:
            results.append({
                "question_id": question_id,
                "ok": False,
                "error": f"不支持的字段：{', '.join(sorted(unknown))}",
            })
            continue
        payload.setdefault("review_approved", True)
        nested = await db.begin_nested()
        try:
            row, changed = await apply_question_update(
                db, question_id, payload, commit=False
            )
            summary = {
                "ok": True,
                "changed": changed,
                "quality_status": row.quality_status,
                "review_reason": review_reason(row),
                "answer": answer_display(row),
            }
        except QuestionReviewError as exc:
            await nested.rollback()
            results.append({
                "question_id": question_id, "ok": False, "error": str(exc),
            })
            continue
        except Exception as exc:  # noqa: BLE001 - isolate one bad batch item
            await nested.rollback()
            logger.warning(
                "batch question review %s failed: %s",
                question_id, type(exc).__name__,
            )
            results.append({
                "question_id": question_id,
                "ok": False,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            })
            continue
        if dry_run:
            await nested.rollback()
        else:
            await nested.commit()
        results.append({"question_id": question_id, **summary})
    succeeded = sum(1 for item in results if item.get("ok"))
    if not dry_run:
        await db.commit()
    else:
        await db.rollback()
    return {
        "dry_run": bool(dry_run),
        "succeeded": succeeded,
        "failed": len(results) - succeeded,
        "results": results,
    }


async def repair_question_context(db: AsyncSession, question_id: str) -> dict:
    try:
        row = await repair_context(db, str(question_id or ""))
    except QuestionReviewError as exc:
        raise DshToolError(str(exc)) from exc
    detail = await _question_detail(db, row)
    detail["message"] = (
        "已补齐作答条件。"
        if not detail["review_reason"]
        else f"已尝试补读，仍有待核对项：{detail['review_reason']}"
    )
    return detail


async def save_question_context(
    db: AsyncSession,
    question_id: str,
    context_text: str,
    pages: list[int] | None = None,
) -> dict:
    try:
        row = await store_question_context(
            db, str(question_id or ""), context_text, pages
        )
    except QuestionReviewError as exc:
        raise DshToolError(str(exc)) from exc
    detail = await _question_detail(db, row)
    detail["message"] = (
        "已保存作答材料。"
        if not detail["review_reason"]
        else f"已保存作答材料，仍有待核对项：{detail['review_reason']}"
    )
    return detail


async def recrop_question(
    db: AsyncSession, question_id: str, bbox: list[float] | None = None
) -> dict:
    try:
        row = await crop_question_image(
            db, str(question_id or ""), bbox, commit=True
        )
    except QuestionReviewError as exc:
        raise DshToolError(str(exc)) from exc
    detail = await _question_detail(db, row)
    detail["message"] = "已保存新的题目裁剪图。"
    return detail


async def inspect_question_image(db: AsyncSession, question_id: str) -> dict:
    try:
        return await inspect_image(db, str(question_id or ""))
    except QuestionReviewError as exc:
        raise DshToolError(str(exc)) from exc


async def reverify_paper_set(db: AsyncSession, set_id: str) -> dict:
    from app.services.paper_set_extraction import (
        PaperSetExtractionError,
        extract_paper_set,
    )

    try:
        result = await extract_paper_set(db, str(set_id or ""))
    except PaperSetExtractionError as exc:
        raise DshToolError(str(exc)) from exc
    except Exception as exc:
        logger.warning(
            "paper set re-verification %s failed: %s", set_id, type(exc).__name__
        )
        raise DshToolError(
            f"套卷复核失败：{type(exc).__name__}: {str(exc)[:200]}"
        ) from exc
    detail = await get_paper_set_detail(db, set_id)
    return {"result": result, "paper_set": detail}


_REVIEW_ITEM_PROPERTIES: dict[str, Any] = {
    "answer": {
        "type": "string",
        "description": "标准答案，例如 C；多选填 AC；判断题写正确或错误。",
    },
    "stem": {"type": "string", "description": "修正后的题干。"},
    "options": {
        "type": "array",
        "description": "修正后的选项数组，每项 {key, text}。",
        "items": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["key", "text"],
        },
    },
    "explanation": {"type": "string", "description": "修正后的解析。"},
    "type": {"type": "string", "enum": ["single", "multiple", "short"]},
    "subject": {"type": "string"},
    "module": {"type": "string"},
    "difficulty": {"type": "integer", "minimum": 1, "maximum": 5},
    "tags": {"type": "array", "items": {"type": "string"}},
    "review_approved": {
        "type": "boolean",
        "description": "复核通过并移入可练；默认 true，传 false 只保存不批准。",
    },
}


TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "save_favorite_knowledge",
        "description": (
            "把整理好的知识结果收藏到「知识挖掘 → 收藏知识」，之后可在收藏知识里随时查看。"
            "只有学生明确要求收藏、收藏知识或把当前结果收起来时调用。"
            "content 必须传完整的知识内容（Markdown），不要省略关键细节；title 可留空自动取首行。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "要收藏的完整知识内容（Markdown）。",
                },
                "title": {
                    "type": "string",
                    "description": "可选短标题；留空时自动取内容第一行。",
                },
            },
            "required": ["content"],
        },
    },
    {
        "name": "list_materials",
        "description": (
            "按标题关键词查找资料库里的资料（忽略空格、标点和全半角差异）。"
            "返回资料 ID、标题、入库状态、套卷数量、待核对答案数量等。"
            "用户只提到资料名时先用它找到 material_id。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "资料标题关键词，可留空列出最近资料。"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
            },
        },
    },
    {
        "name": "search_material_chunks",
        "description": (
            "按关键词检索一份或多份资料的分块内容（语义+关键词混合检索），返回相关片段、页码和出处。"
            "用户用 @ 指定了资料、或问题依赖某份资料内容时，用它按需获取上下文，可多次换关键词检索；"
            "做多篇对比或深度分析时把 top_k 调大（最多 20），并把相关页读全。"
            "content 是约 1200 字摘录；需要整页原文再用 read_material_pages。"
            "不传资料 ID 时在全部资料中检索。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词或问题。"},
                "material_id": {"type": "string", "description": "单份资料 ID，可留空。"},
                "material_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 10,
                    "description": "多份资料 ID，可留空。",
                },
                "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_material_overview",
        "description": (
            "查看一份资料的套卷和答案状态。返回每套卷的 set_id、页码范围、已有答案、"
            "待核对题号与原因。核对套卷答案时先用它确定哪些套卷需要处理。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"material_id": {"type": "string"}},
            "required": ["material_id"],
        },
    },
    {
        "name": "get_paper_set_detail",
        "description": "查看一套卷的完整答案、待核对题号、答案出处页和答案册信息。",
        "inputSchema": {
            "type": "object",
            "properties": {"set_id": {"type": "string"}},
            "required": ["set_id"],
        },
    },
    {
        "name": "read_material_pages",
        "description": (
            "读取题本 PDF 指定页的已识别文字（含文字层或 OCR），适合核对题干、材料或题本内嵌答案。"
            f"一次最多 {MAX_PAGES_PER_READ} 页。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material_id": {"type": "string"},
                "pages": {
                    "type": "array", "items": {"type": "integer", "minimum": 1},
                    "minItems": 1, "maxItems": MAX_PAGES_PER_READ,
                },
            },
            "required": ["material_id", "pages"],
        },
    },
    {
        "name": "locate_answer_book_pages",
        "description": (
            "在答案册 PDF 中定位某一套卷的页码。传入 question_numbers 时返回对应题目所在页及下一页，"
            "不传时返回该套卷前几页。结果里的 pages 可直接交给 read_answer_book_pages。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material_id": {"type": "string"},
                "set_title": {"type": "string", "description": "套卷标题，如「练习题 19 套」。"},
                "question_numbers": {
                    "type": "array", "items": {"type": "integer", "minimum": 1},
                },
            },
            "required": ["material_id", "set_title"],
        },
    },
    {
        "name": "read_answer_book_pages",
        "description": (
            "OCR 读取答案册 PDF 指定页的文字，返回每页文本（含题号、【参考答案】、解析等）。"
            f"一次最多 {MAX_PAGES_PER_READ} 页。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material_id": {"type": "string"},
                "pages": {
                    "type": "array", "items": {"type": "integer", "minimum": 1},
                    "minItems": 1, "maxItems": MAX_PAGES_PER_READ,
                },
            },
            "required": ["material_id", "pages"],
        },
    },
    {
        "name": "read_answer_book_for_set",
        "description": (
            "一步定位并 OCR 读取某一套卷在答案册里的相关页面：传入 set_title 和待核对的 question_numbers，"
            "自动读取这些题目所在页及下一页的文字。核对套卷答案时优先用它。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material_id": {"type": "string"},
                "set_title": {"type": "string"},
                "question_numbers": {
                    "type": "array", "items": {"type": "integer", "minimum": 1},
                },
            },
            "required": ["material_id", "set_title"],
        },
    },
    {
        "name": "save_paper_set_answers",
        "description": (
            "保存核对后的套卷答案（题号 -> 字母，多选可填多个字母），会清除对应题号的待核对标记。"
            "把从答案册/题本确认的页码放进 evidence 可记录出处。只保存有依据的答案。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "set_id": {"type": "string"},
                "answers": {
                    "type": "object",
                    "description": "题号到答案字母的映射，例如 {\"6\": \"C\", \"15\": \"B\"}。",
                    "additionalProperties": {"type": "string"},
                    "minProperties": 1,
                },
                "evidence": {
                    "type": "object",
                    "description": "可选题号到答案出处页的映射，例如 {\"6\": {\"page\": 49}}。",
                    "additionalProperties": {
                        "type": "object",
                        "properties": {
                            "page": {"type": "integer", "minimum": 1},
                            "explanation_page": {"type": "integer", "minimum": 1},
                        },
                    },
                },
            },
            "required": ["set_id", "answers"],
        },
    },
    {
        "name": "list_review_questions",
        "description": (
            "列出题库中待复核（quality_status=needs_review）的题目，可按资料、模块、来源、原因筛选。"
            "返回 question_id、来源、页码范围、题号、待复核原因、是否有答案/题图/裁剪框、题干摘要，"
            "以及各原因数量统计。复核题库时先用它了解待处理清单。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material_id": {"type": "string", "description": "只查某份资料，可留空。"},
                "module": {"type": "string", "description": "例如 数量关系、资料分析。"},
                "source": {"type": "string", "description": "vision / material / paper_set / seed。"},
                "reason": {"type": "string", "description": "按待复核原因关键词过滤，如 答案缺失。"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
        },
    },
    {
        "name": "get_question_detail",
        "description": (
            "查看一道题的完整信息：题干、选项、当前答案、解析、待复核原因、作答材料、"
            "来源页、所属资料/套卷、题图和裁剪框是否存在、是否被试卷引用。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"question_id": {"type": "string"}},
            "required": ["question_id"],
        },
    },
    {
        "name": "lookup_question_answers",
        "description": (
            "批量从已解析的答案表（material.answer_map_json）查找待复核题的答案。返回每道题的 found、"
            "answer、所属套卷与题号。找不到时说明原因，可再用 read_material_pages / 答案册工具核对原页。"
            "一次最多 100 道题。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 100,
                },
            },
            "required": ["question_ids"],
        },
    },
    {
        "name": "review_question",
        "description": (
            "复核并修改一道非套卷题：可填答案、改题干/选项/解析/模块/标签/难度，并通过与题库编辑页相同的校验。"
            "review_approved 默认 true；校验不通过（答案缺失、缺材料、缺原图等）会返回具体原因。"
            "被试卷引用的题会自动保留旧版本。套卷题请使用 save_paper_set_answers 或 reverify_paper_set。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question_id": {"type": "string"},
                **_REVIEW_ITEM_PROPERTIES,
            },
            "required": ["question_id"],
        },
    },
    {
        "name": "review_questions_batch",
        "description": (
            "批量复核题目，每项包含 question_id 和要修改的字段（如 answer），默认对每项 review_approved=true。"
            "一次最多 50 项，会逐题校验并返回每题成功或失败原因，适合把答案表结果批量写回。"
            "dry_run=true 时只校验不保存。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 50,
                    "items": {
                        "type": "object",
                        "properties": {
                            "question_id": {"type": "string"},
                            **_REVIEW_ITEM_PROPERTIES,
                        },
                        "required": ["question_id"],
                    },
                },
                "dry_run": {"type": "boolean", "default": False},
            },
            "required": ["items"],
        },
    },
    {
        "name": "repair_question_context",
        "description": (
            "对缺少数值条件的资料题，从同题原 PDF 页面重新补读条件并保存，结果会按校验规则更新状态。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"question_id": {"type": "string"}},
            "required": ["question_id"],
        },
    },
    {
        "name": "save_question_context",
        "description": (
            "给一道非套卷题保存共用作答材料（context_text）及材料所在页码；保存后重新检查是否还缺材料，"
            "再由 review_question 复核通过。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question_id": {"type": "string"},
                "context_text": {"type": "string"},
                "pages": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1},
                },
            },
            "required": ["question_id", "context_text"],
        },
    },
    {
        "name": "recrop_question",
        "description": (
            "重新裁剪非套卷题的题图。传入 bbox=[x1,y1,x2,y2]（归一化 0–1）时按给定框裁剪；"
            "不传 bbox 时调用已配置的多模态模型在原页上自动定位整题范围。"
            "缺原图或需要重新裁剪时使用，完成后可再调用 review_question 复核通过。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question_id": {"type": "string"},
                "bbox": {
                    "type": "array",
                    "items": {"type": "number", "minimum": 0, "maximum": 1},
                    "minItems": 4,
                    "maxItems": 4,
                },
            },
            "required": ["question_id"],
        },
    },
    {
        "name": "inspect_question_image",
        "description": (
            "调用多模态模型检查一道题的题图（或原页）：转录印刷题号、题干、选项、可见答案、"
            "图表材料和是否完整，并与题库记录比对，返回 JSON 观察结果。用于人工/模型判断是否需要修改或重裁。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"question_id": {"type": "string"}},
            "required": ["question_id"],
        },
    },
    {
        "name": "reverify_paper_set",
        "description": (
            "重新解析一套已识别的套卷并重新做裁图与材料复核（会调用多模态模型，耗时较长）。"
            "用于处理套卷 review_items 中的印刷题号不符、材料不匹配、图表不完整、裁图缺失等问题。"
            "完成后返回新的复核结果与剩余待复核项。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"set_id": {"type": "string"}},
            "required": ["set_id"],
        },
    },
]

TOOL_HANDLERS = {
    "save_favorite_knowledge": save_favorite_knowledge,
    "list_materials": list_materials,
    "search_material_chunks": search_material_chunks,
    "get_material_overview": get_material_overview,
    "get_paper_set_detail": get_paper_set_detail,
    "read_material_pages": read_material_pages,
    "locate_answer_book_pages": locate_answer_book_pages,
    "read_answer_book_pages": read_answer_book_pages,
    "read_answer_book_for_set": read_answer_book_for_set,
    "save_paper_set_answers": save_answers,
    "list_review_questions": list_review_questions,
    "get_question_detail": get_question_detail,
    "lookup_question_answers": lookup_question_answers,
    "review_question": review_question,
    "review_questions_batch": review_questions_batch,
    "repair_question_context": repair_question_context,
    "save_question_context": save_question_context,
    "recrop_question": recrop_question,
    "inspect_question_image": inspect_question_image,
    "reverify_paper_set": reverify_paper_set,
}


async def dispatch_tool(db: AsyncSession, name: str, arguments: Any) -> Any:
    handler = TOOL_HANDLERS.get(name)
    if handler is None:
        raise DshToolError(f"未知工具：{name}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise DshToolError("工具参数必须是 JSON 对象。")
    return await handler(db, **arguments)
