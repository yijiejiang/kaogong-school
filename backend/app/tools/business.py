"""ADK tool wrappers around the shared Kaogong business services.

The functions here are small adapters over :mod:`app.services.dsh_tools` so
existing ADK agents (organizer, collector, single assistant) can use the same
validated business operations as DeepSeek Harness. Business rules and
validation stay in the service layer.
"""

from __future__ import annotations

import logging
from typing import Any

from google.adk.tools import ToolContext

from app.db.session import SessionLocal
from app.services import dsh_tools

logger = logging.getLogger(__name__)


def _mentioned_ids(tool_context: ToolContext | None) -> list[str]:
    state = getattr(tool_context, "state", None) or {}
    raw = state.get("mentioned_material_ids") or []
    if isinstance(raw, str):
        raw = [raw]
    result: list[str] = []
    for item in raw:
        value = str(item).strip()
        if value and value not in result:
            result.append(value)
    return result


def resolve_material_id(tool_context: ToolContext | None, material_id: str = "") -> str:
    """Use an explicit material_id, otherwise a @-mentioned or UI-selected material."""
    if material_id and str(material_id).strip():
        return str(material_id).strip()
    state = getattr(tool_context, "state", None) or {}
    mentioned = _mentioned_ids(tool_context)
    if mentioned:
        return mentioned[0]
    return str(state.get("active_material_id") or "").strip()


def _ok(payload: dict) -> dict:
    result = dict(payload)
    if "status" in result and result["status"] != "success":
        result.setdefault("domain_status", result["status"])
    result["status"] = "success"
    return result


def _domain_status(result: dict, key: str) -> dict:
    if "domain_status" in result:
        result[key] = result.pop("domain_status")
    return result


def _error(message: str) -> dict:
    return {"status": "error", "message": message}


async def _run(operation: str, action):
    try:
        async with SessionLocal() as db:
            return _ok(await action(db))
    except dsh_tools.DshToolError as exc:
        return _error(str(exc))
    except Exception as exc:
        logger.exception("ADK business tool %s failed", operation)
        return _error(f"{type(exc).__name__}: {str(exc)[:200]}")


async def search_material_chunks(
    tool_context: ToolContext,
    query: str,
    material_id: str = "",
    top_k: int = 8,
) -> dict:
    """按关键词检索资料分块内容（文档/网页/PDF 都适用），返回相关片段与页码出处。

    用户用 @ 指定了资料或当前选中了资料时，默认在这些资料内检索；都没有时检索全部资料。
    回答资料内容相关问题时按需调用，可换关键词多次检索；需要整页原文再用 read_material_pages。

    Args:
        query: 检索关键词或问题。
        material_id: 可选；指定单份资料 ID。
        top_k: 返回片段数（1-20，默认 8）。
    """
    explicit = str(material_id or "").strip()
    if explicit:
        ids: list[str] = [explicit]
    else:
        mentioned = _mentioned_ids(tool_context)
        state = getattr(tool_context, "state", None) or {}
        active = str(state.get("active_material_id") or "").strip()
        ids = mentioned or ([active] if active else [])
    result = await _run(
        "search_material_chunks",
        lambda db: dsh_tools.search_material_chunks(
            db, query, material_ids=ids or None, top_k=top_k
        ),
    )
    if isinstance(result, dict) and result.get("status") == "success":
        result["message"] = result.get(
            "message",
            "下面是在相关资料中检索到的片段。" if result.get("chunks") else "没有找到相关片段。",
        )
    return result


async def get_material_overview(
    tool_context: ToolContext, material_id: str = ""
) -> dict:
    """查看一份资料的完整状态：入库/OCR/索引覆盖、失败页、最近任务、答案册、套卷和待复核题数量。

    不传 material_id 时使用当前页面选中的资料。诊断资料问题时先调用它。
    """
    resolved = resolve_material_id(tool_context, material_id)
    if not resolved:
        return _error("请提供 material_id，或先在资料库展开一份资料。")
    result = await _run(
        "get_material_overview",
        lambda db: dsh_tools.get_material_overview(db, resolved),
    )
    return _domain_status(result, "material_status")


async def read_material_pages(
    tool_context: ToolContext, pages: list[int], material_id: str = ""
) -> dict:
    """读取题本/资料 PDF 指定页的已识别文字（OCR 或文字层），一次最多 16 页。

    Args:
        pages: 页码数组，例如 [5, 6]。
        material_id: 可选；不传时使用当前选中的资料。
    """
    resolved = resolve_material_id(tool_context, material_id)
    if not resolved:
        return _error("请提供 material_id，或先在资料库展开一份资料。")
    return await _run(
        "read_material_pages",
        lambda db: dsh_tools.read_material_pages(db, resolved, pages),
    )


async def get_paper_set_detail(tool_context: ToolContext, set_id: str) -> dict:
    """查看一套卷的答案、待核对题、裁图复核项、答案册和已通过复核数量。"""
    result = await _run(
        "get_paper_set_detail",
        lambda db: dsh_tools.get_paper_set_detail(db, set_id),
    )
    return _domain_status(result, "paper_set_status")


async def locate_answer_book_pages(
    tool_context: ToolContext,
    set_title: str,
    question_numbers: list[int] | None = None,
    material_id: str = "",
) -> dict:
    """在答案册 PDF 中定位某套卷的页码。

    Args:
        set_title: 套卷标题，例如「练习题 19 套」。
        question_numbers: 可选，待核对题号；会返回对应题目所在页及下一页。
        material_id: 可选；不传时使用当前选中的资料。
    """
    resolved = resolve_material_id(tool_context, material_id)
    if not resolved:
        return _error("请提供 material_id，或先在资料库展开一份资料。")
    return await _run(
        "locate_answer_book_pages",
        lambda db: dsh_tools.locate_answer_book_pages(
            db, resolved, set_title, question_numbers
        ),
    )


async def read_answer_book_pages(
    tool_context: ToolContext, pages: list[int], material_id: str = ""
) -> dict:
    """OCR 读取答案册 PDF 指定页的文字，返回题号、【参考答案】和解析，一次最多 8 页。"""
    resolved = resolve_material_id(tool_context, material_id)
    if not resolved:
        return _error("请提供 material_id，或先在资料库展开一份资料。")
    return await _run(
        "read_answer_book_pages",
        lambda db: dsh_tools.read_answer_book_pages(db, resolved, pages),
    )


async def read_answer_book_for_set(
    tool_context: ToolContext,
    set_title: str,
    question_numbers: list[int] | None = None,
    material_id: str = "",
) -> dict:
    """一步定位并 OCR 读取某套卷在答案册里的相关页面，核对套卷答案时优先使用。"""
    resolved = resolve_material_id(tool_context, material_id)
    if not resolved:
        return _error("请提供 material_id，或先在资料库展开一份资料。")
    return await _run(
        "read_answer_book_for_set",
        lambda db: dsh_tools.read_answer_book_for_set(
            db, resolved, set_title, question_numbers
        ),
    )


async def save_paper_set_answers(
    tool_context: ToolContext,
    set_id: str,
    answers: dict[str, str],
    evidence: dict[str, dict] | None = None,
) -> dict:
    """保存核对后的套卷答案（题号 -> 字母），合并原有答案并清除对应待核对标记。

    Args:
        set_id: 套卷 ID。
        answers: 例如 {"6": "C"}。
        evidence: 可选，例如 {"6": {"page": 49}}。
    """
    return _domain_status(
        await _run(
            "save_paper_set_answers",
            lambda db: dsh_tools.save_answers(db, set_id, answers, evidence),
        ),
        "paper_set_status",
    )


async def reverify_paper_set(tool_context: ToolContext, set_id: str) -> dict:
    """重新解析一套已识别的套卷并重新做裁图与材料复核（会调用多模态模型，耗时较长）。"""
    return await _run(
        "reverify_paper_set",
        lambda db: dsh_tools.reverify_paper_set(db, set_id),
    )


async def list_review_questions(
    tool_context: ToolContext,
    material_id: str = "",
    module: str = "",
    source: str = "",
    reason: str = "",
    limit: int = 20,
    offset: int = 0,
) -> dict:
    """列出题库中待复核（needs_review）的题目，可按资料、模块、来源、原因筛选。

    material_id 留空时列出全部资料的待复核题；只查某份资料时先调用 get_material_overview 获取 material_id。
    """
    return await _run(
        "list_review_questions",
        lambda db: dsh_tools.list_review_questions(
            db, material_id, module, source, reason, limit, offset
        ),
    )


async def get_question_detail(tool_context: ToolContext, question_id: str) -> dict:
    """查看一道待复核题/题目的完整信息：题干、选项、答案、材料、原页、题图和复核原因。"""
    return await _run(
        "get_question_detail",
        lambda db: dsh_tools.get_question_detail(db, question_id),
    )


async def lookup_question_answers(
    tool_context: ToolContext, question_ids: list[str]
) -> dict:
    """批量从已解析答案表查找答案，一次最多 100 道题。"""
    return await _run(
        "lookup_question_answers",
        lambda db: dsh_tools.lookup_question_answers(db, question_ids),
    )


async def review_question(
    tool_context: ToolContext,
    question_id: str,
    answer: str | None = None,
    stem: str | None = None,
    options: list[dict] | None = None,
    explanation: str | None = None,
    type: str | None = None,
    subject: str | None = None,
    module: str | None = None,
    difficulty: int | None = None,
    tags: list[str] | None = None,
    review_approved: bool = True,
) -> dict:
    """复核并修改一道非套卷题：可填答案、改题干/选项/解析/模块/标签/难度并移入可练。

    校验不通过时返回 error；套卷题请用 save_paper_set_answers 或 reverify_paper_set。
    """
    fields: dict[str, Any] = {
        "answer": answer,
        "stem": stem,
        "options": options,
        "explanation": explanation,
        "type": type,
        "subject": subject,
        "module": module,
        "difficulty": difficulty,
        "tags": tags,
        "review_approved": review_approved,
    }
    payload = {key: value for key, value in fields.items() if value is not None}
    return await _run(
        "review_question",
        lambda db: dsh_tools.review_question(db, question_id, **payload),
    )


async def review_questions_batch(
    tool_context: ToolContext,
    items: list[dict],
    dry_run: bool = False,
) -> dict:
    """批量复核题目，每项包含 question_id 和修改字段（如 answer、review_approved），一次最多 50 项。

    dry_run=true 时只校验不保存。
    """
    return await _run(
        "review_questions_batch",
        lambda db: dsh_tools.review_questions_batch(db, items, dry_run),
    )


async def repair_question_context(
    tool_context: ToolContext, question_id: str
) -> dict:
    """对缺少数值条件的资料题，从同题原 PDF 页面补读条件并保存。"""
    return await _run(
        "repair_question_context",
        lambda db: dsh_tools.repair_question_context(db, question_id),
    )


async def save_question_context(
    tool_context: ToolContext,
    question_id: str,
    context_text: str,
    pages: list[int] | None = None,
) -> dict:
    """给一道非套卷题保存共用的作答材料及材料所在页码。"""
    return await _run(
        "save_question_context",
        lambda db: dsh_tools.save_question_context(
            db, question_id, context_text, pages
        ),
    )


async def recrop_question(
    tool_context: ToolContext,
    question_id: str,
    bbox: list[float] | None = None,
) -> dict:
    """重新裁剪非套卷题的题图。

    传 bbox=[x1,y1,x2,y2]（归一化 0-1）按给定框裁剪；不传时调用多模态模型在原页自动定位整题范围。
    """
    return await _run(
        "recrop_question",
        lambda db: dsh_tools.recrop_question(db, question_id, bbox),
    )


async def inspect_question_image(
    tool_context: ToolContext, question_id: str
) -> dict:
    """调用多模态模型检查一道题的题图或原页，并与题库记录比对。"""
    return await _run(
        "inspect_question_image",
        lambda db: dsh_tools.inspect_question_image(db, question_id),
    )


MATERIAL_TOOLS = [
    search_material_chunks,
    get_material_overview,
    read_material_pages,
    get_paper_set_detail,
    locate_answer_book_pages,
    read_answer_book_pages,
    read_answer_book_for_set,
    save_paper_set_answers,
    reverify_paper_set,
]

QUESTION_REVIEW_TOOLS = [
    list_review_questions,
    get_question_detail,
    lookup_question_answers,
    review_question,
    review_questions_batch,
    repair_question_context,
    save_question_context,
    recrop_question,
    inspect_question_image,
]

ALL_BUSINESS_TOOLS = [*MATERIAL_TOOLS, *QUESTION_REVIEW_TOOLS]
