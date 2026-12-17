"""Business tools exposed to DeepSeek Harness for fallback tasks.

The MCP server in :mod:`app.services.dsh_mcp_server` dispatches tool calls to
these functions. They use the same database and validation rules as the HTTP
API so changes made by Harness are visible everywhere in the app.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any

import pymupdf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR
from app.db.models import Material, MaterialPdfPage, PaperSet
from app.rag.ocr import ocr_image
from app.services.answer_key import (
    _numbered_practice_key,
    find_answer_pdf_page,
    load_set_answers,
    missing_answer_numbers,
)
from app.services.paper_set_answers import PaperAnswerError
from app.services.paper_set_answers import save_paper_set_answers as store_answers
from app.services.paper_set_pdf import original_pdf_path
from app.services.question_identity import QuestionRevisionConflict

logger = logging.getLogger(__name__)

MAX_PAGE_CHARS = 7000
MAX_PAGES_PER_READ = 8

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
    return {
        "paper_set_count": len(sets),
        "sets_with_answer_issues": with_issues,
        "pending_answer_count": total,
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


async def list_materials(db: AsyncSession, query: str = "", limit: int = 10) -> dict:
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

    selected = matches[:limit]
    materials = []
    for row in selected:
        summary = await _issue_summary(db, row.id)
        materials.append({
            "material_id": row.id,
            "title": row.title,
            "status": row.status,
            "doc_kind": row.doc_kind,
            "pdf_pages": row.pdf_page_count,
            "pdf_index_status": row.pdf_index_status,
            "detection_status": row.detection_status,
            "answer_status": row.answer_status,
            "answer_filename": row.answer_filename,
            **summary,
        })
    result: dict[str, Any] = {"materials": materials, "count": len(materials)}
    if normalized_query and not selected:
        result["recent_titles"] = [
            {"material_id": row.id, "title": row.title} for row in rows[:5]
        ]
        result["message"] = "没有找到标题匹配的资料，可以换用更短的关键词。"
    return result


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
        "paper_set_count": len(paper_sets),
        "sets_with_answer_issues": sets_with_issues,
        "pending_answer_total": pending_total,
        "paper_sets": paper_sets,
    }


async def get_paper_set_detail(db: AsyncSession, set_id: str) -> dict:
    row = await db.get(PaperSet, str(set_id or ""))
    if row is None:
        raise DshToolError(f"套卷不存在：{set_id}")
    material = await db.get(Material, row.material_id)
    issues = _issues(row)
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


TOOL_SPECS: list[dict[str, Any]] = [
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
]

TOOL_HANDLERS = {
    "list_materials": list_materials,
    "get_material_overview": get_material_overview,
    "get_paper_set_detail": get_paper_set_detail,
    "read_material_pages": read_material_pages,
    "locate_answer_book_pages": locate_answer_book_pages,
    "read_answer_book_pages": read_answer_book_pages,
    "read_answer_book_for_set": read_answer_book_for_set,
    "save_paper_set_answers": save_answers,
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
