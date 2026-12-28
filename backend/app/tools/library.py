"""Tools for the collector, organizer and knowledge agents."""

import asyncio
import json
import logging
import os
import time

import httpx
from google.adk.tools import ToolContext
from sqlalchemy import select

from app.config import get_settings
from app.db.models import Job, KnowledgeUnit, Mastery, Material, Skill
from app.db.session import SessionLocal
from app.rag.embeddings import get_embedding_service
from app.rag.index import (
    get_knowledge_card as fetch_knowledge_card,
)
from app.rag.index import (
    list_knowledge_tree as fetch_knowledge_tree,
)
from app.rag.index import (
    search_knowledge as search_index,
)
from app.rag.parsers import ParseError, UnsafeUrl, is_public_url
from app.schemas.materials import ReindexRequest
from app.services import dsh_tools
from app.services.deepseek_tools import (
    DeepSeekError,
    fetch_page,
)
from app.services.deepseek_tools import (
    resolve_config as resolve_deepseek,
)
from app.services.deepseek_tools import (
    search as deepseek_search,
)
from app.services.favorite_knowledge import (
    FavoriteKnowledgeError,
)
from app.services.favorite_knowledge import (
    save_favorite as store_favorite,
)
from app.services.ingestion import create_url_material
from app.services.ingestion import reindex_material as reindex_service
from app.services.knowledge_deck import generate_unit_deck
from app.services.settings_service import load_llm_settings
from app.services.skill_packs import skill_source_label
from app.services.usage import record_service_usage
from app.tools.business import resolve_material_id

logger = logging.getLogger(__name__)


def _material_brief(material: Material) -> dict:
    return {
        "id": material.id,
        "material_id": material.id,
        "title": material.title,
        "kind": material.kind,
        "status": material.status,
        "subject": material.subject,
        "module": material.module,
        "chunk_count": material.chunk_count,
        "has_search_index": material.chunk_count > 0,
        "pdf_pages": material.pdf_page_count,
        "pdf_mode": material.pdf_mode,
        "ocr_engine": material.ocr_engine,
        "pdf_index_status": material.pdf_index_status,
        "doc_kind": material.doc_kind,
        "paper_set_detection_status": material.detection_status,
        "answer_status": material.answer_status,
        "answer_filename": material.answer_filename,
        "extract_questions": material.extract_questions,
        "error": material.error,
        "source_url": material.source_url,
    }


def _cite_time(seconds: float) -> str:
    total = max(0, int(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def _citations(chunks: list[dict]) -> list[str]:
    citations: list[str] = []
    for hit in chunks:
        title = hit.get("material_title") or "资料"
        page = hit.get("page")
        start = hit.get("time_start")
        if start is not None:
            suffix = f"{_cite_time(float(start))}"
            end = hit.get("time_end")
            if end is not None:
                suffix += f"–{_cite_time(float(end))}"
            citations.append(f"《{title}》{suffix}")
        else:
            citations.append(f"《{title}》" + (f"第 {page} 页" if page else ""))
    return citations


def _mentioned_material_ids(tool_context: ToolContext) -> list[str]:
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


async def _run_search(
    query: str,
    subject: str,
    module: str,
    top_k: int,
    material_ids: list[str] | None = None,
) -> dict:
    async with SessionLocal() as db:
        llm = await load_llm_settings(db)
        embedder = get_embedding_service(llm)
        data = await search_index(
            db,
            query,
            embedder,
            top_k=top_k,
            subject=subject,
            module=module,
            material_ids=material_ids,
            content_limit=1200,
        )
    chunks = data["chunks"]
    return {
        "status": "success",
        "query": query,
        "cards": data["cards"],
        "chunks": chunks,
        "citations": _citations(chunks),
        "message": (
            f"找到 {len(chunks)} 条相关资料。"
            if chunks
            else "资料库还没有找到相关内容。"
        ),
    }


async def list_materials(
    tool_context: ToolContext,
    query: str = "",
    status: str = "",
    limit: int = 10,
) -> dict:
    """List materials and their ingestion/review status, optionally filtered.

    Args:
        query: Title keyword; spacing and punctuation differences are ignored. Leave empty for recent materials.
        status: Optional material status filter, e.g. "ready", "processing", "failed".
        limit: Maximum number of materials to return (1-20).
    """
    async with SessionLocal() as db:
        data = await dsh_tools.list_materials(
            db, query=query, limit=limit, status=status
        )
    return {
        "status": "success",
        **data,
        "message": (
            "下面是匹配的资料与入库状态。"
            if data.get("materials")
            else "没有找到匹配的资料。"
        ),
    }


async def search_knowledge(
    query: str,
    subject: str,
    module: str,
    tool_context: ToolContext,
) -> dict:
    """Search the knowledge base and return matching cards and source chunks.

    Args:
        query: The student's question or search phrase.
        subject: "行测", "申论", or an empty string when unknown.
        module: A module name such as "资料分析", or an empty string.

    Returns cards, chunks and citation strings. Only answer from this result.
    When the student @-mentioned materials, chunks are scoped to those materials.
    """
    mentioned = _mentioned_material_ids(tool_context)
    return await _run_search(
        query, subject, module, top_k=8, material_ids=mentioned or None
    )


async def search_materials(
    query: str, tool_context: ToolContext, material_id: str = ""
) -> dict:
    """Search indexed material chunks without the knowledge-card layer.

    Args:
        query: What to look for in the uploaded materials.
        material_id: Optional material ID to restrict the search to one material.
            When omitted, @-mentioned materials in the current message are used as the scope.

    Returns matching chunks and citation strings.
    """
    explicit = str(material_id or "").strip()
    if explicit:
        scoped = [explicit]
    else:
        scoped = _mentioned_material_ids(tool_context)
    return await _run_search(query, "", "", top_k=8, material_ids=scoped or None)


async def get_knowledge_card(kp_id: str, tool_context: ToolContext) -> dict:
    """Read one knowledge card and its source chunks.

    Args:
        kp_id: Stable knowledge-point id, for example "xingce-ziliao-susuan".

    Returns the card summary, methods, traps and up to three source chunks.
    """
    async with SessionLocal() as db:
        data = await fetch_knowledge_card(db, kp_id)
    if data is None:
        return {"status": "not_found", "message": f"没有找到知识点 {kp_id}。"}
    return {"status": "success", "card": data}


async def list_knowledge_tree(tool_context: ToolContext) -> dict:
    """Return the built-in 行测/申论 knowledge tree with chunk counts."""
    async with SessionLocal() as db:
        nodes = await fetch_knowledge_tree(db)
    return {"status": "success", "nodes": nodes, "count": len(nodes)}


def _json_list(value: str) -> list:
    try:
        parsed = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []


def _skill_payload(skill: Skill) -> dict:
    return {
        "id": skill.id,
        "name": skill.name,
        "source": skill.source or "manual",
        "source_ref": skill.source_ref,
        "source_label": skill_source_label(
            skill.source or "manual", skill.source_ref or ""
        ),
        "subject": skill.subject,
        "module": skill.module,
        "knowledge_point_id": skill.knowledge_point_id,
        "knowledge_point_name": skill.knowledge_point_name,
        "summary": skill.summary,
        "conditions": _json_list(skill.conditions_json),
        "steps": _json_list(skill.steps_json),
        "pitfalls": _json_list(skill.pitfalls_json),
        "exam_patterns": _json_list(skill.exam_patterns_json),
        "signals": _json_list(skill.signals_json),
        "variants": _json_list(skill.variants_json),
        "question_design": _json_list(skill.question_design_json),
        "connections": _json_list(skill.connections_json),
        "difficulty": skill.difficulty,
        "confidence": skill.confidence,
        "status": skill.status,
        "source_unit_count": len(_json_list(skill.source_unit_ids_json)),
    }


async def find_skills(
    query: str = "",
    subject: str = "",
    module: str = "",
    tool_context: ToolContext | None = None,
) -> dict:
    """Find reusable skills by keyword, subject or module.

    Args:
        query: Skill name, method or knowledge point keyword.
        subject: Optional subject filter, e.g. 行测.
        module: Optional module filter, e.g. 资料分析.
    """
    async with SessionLocal() as db:
        rows = list(
            (
                await db.execute(
                    select(Skill)
                    .where(Skill.status != "rejected")
                    .order_by(Skill.module, Skill.name)
                )
            ).scalars()
        )
    keyword = query.strip().lower()
    matched = []
    for skill in rows:
        if subject and skill.subject != subject:
            continue
        if module and skill.module != module:
            continue
        haystack = " ".join(
            [
                skill.name,
                skill.source_ref,
                skill.source,
                skill.summary,
                skill.knowledge_point_name,
                " ".join(_json_list(skill.signals_json)),
                " ".join(_json_list(skill.exam_patterns_json)),
            ]
        ).lower()
        if keyword and keyword not in haystack:
            continue
        matched.append(_skill_payload(skill))
    return {
        "status": "success",
        "query": query,
        "count": len(matched),
        "skills": matched[:20],
    }


async def list_skill_catalog(
    tool_context: ToolContext | None = None,
) -> dict:
    """List all skill names grouped by module.

    Use this first when you are unsure which skill covers the student's question.
    Returns only names and modules, so it stays small.
    """
    async with SessionLocal() as db:
        rows = list(
            (
                await db.execute(
                    select(Skill)
                    .where(Skill.status != "rejected")
                    .order_by(Skill.module, Skill.name)
                )
            ).scalars()
        )
    groups: dict[str, list[str]] = {}
    for skill in rows:
        groups.setdefault(f"{skill.subject}·{skill.module}", []).append(
            skill.name
        )
    return {
        "status": "success",
        "total": len(rows),
        "modules": [
            {"module": key, "count": len(names), "skills": names}
            for key, names in groups.items()
        ],
    }


async def load_module_skills(
    module: str,
    tool_context: ToolContext | None = None,
) -> dict:
    """Load the full content of every skill in one module.

    Use this when the student asks about a whole module, or when one question
    may involve several skills. Keep the module string short, e.g. 资料分析.

    Args:
        module: Module name, e.g. 资料分析 / 数量关系 / 判断推理.
    """
    module = module.strip()
    if not module:
        return {"status": "error", "message": "请指定模块。"}
    async with SessionLocal() as db:
        rows = list(
            (
                await db.execute(
                    select(Skill)
                    .where(Skill.status != "rejected", Skill.module == module)
                    .order_by(Skill.name)
                )
            ).scalars()
        )
    return {
        "status": "success",
        "module": module,
        "count": len(rows),
        "skills": [_skill_payload(skill) for skill in rows],
    }


async def get_skill_detail(
    skill_id_or_name: str,
    tool_context: ToolContext | None = None,
) -> dict:
    """Read one skill's full detail, steps, exam patterns and source units.

    Args:
        skill_id_or_name: Skill id or skill name shown by find_skills.
    """
    if not skill_id_or_name and tool_context is not None:
        skill_id_or_name = tool_context.state.get("last_skill_id", "")
    if not skill_id_or_name:
        return {"status": "not_found", "message": "请先指定技能。"}
    async with SessionLocal() as db:
        skill = await db.get(Skill, skill_id_or_name)
        if skill is None:
            rows = list(
                (
                    await db.execute(
                        select(Skill).where(
                            Skill.name == skill_id_or_name,
                            Skill.status != "rejected",
                        )
                    )
                ).scalars()
            )
            if not rows:
                rows = list(
                    (
                        await db.execute(
                            select(Skill).where(
                                Skill.name.contains(skill_id_or_name),
                                Skill.status != "rejected",
                            )
                        )
                    ).scalars()
                )
            skill = rows[0] if rows else None
        if skill is None:
            return {"status": "not_found", "message": "没有找到对应技能。"}
        source_ids = _json_list(skill.source_unit_ids_json)[-8:]
        units = []
        if source_ids:
            unit_rows = list(
                (
                    await db.execute(
                        select(KnowledgeUnit).where(
                            KnowledgeUnit.id.in_(source_ids)
                        )
                    )
                ).scalars()
            )
            material_ids = {unit.material_id for unit in unit_rows}
            material_rows = list(
                (
                    await db.execute(
                        select(Material).where(Material.id.in_(material_ids))
                    )
                ).scalars()
            )
            materials = {item.id: item.title for item in material_rows}
            units = [
                {
                    "title": unit.title,
                    "summary": unit.summary,
                    "material_title": materials.get(unit.material_id, ""),
                }
                for unit in unit_rows
            ]
    if tool_context is not None:
        tool_context.state["last_skill_id"] = skill.id
    return {
        "status": "success",
        "skill": _skill_payload(skill),
        "source_units": units,
    }


async def get_skill_overview(
    subject: str = "",
    module: str = "",
    tool_context: ToolContext | None = None,
) -> dict:
    """Summarize the student's skill map and list weak skills.

    Args:
        subject: Optional subject filter.
        module: Optional module filter.
    """
    user_id = "local-user"
    if tool_context is not None:
        state = getattr(tool_context, "state", None) or {}
        user_id = str(state.get("user_id") or user_id)
    async with SessionLocal() as db:
        skills = list(
            (
                await db.execute(
                    select(Skill).where(Skill.status != "rejected")
                )
            ).scalars()
        )
        mastery_rows = list(
            (
                await db.execute(
                    select(Mastery).where(Mastery.user_id == user_id)
                )
            ).scalars()
        )
    mastery = {row.knowledge_point_id: row for row in mastery_rows}
    counts = {
        "strong": 0,
        "practicing": 0,
        "learning": 0,
        "unpracticed": 0,
    }
    weak: list[dict] = []
    for skill in skills:
        if subject and skill.subject != subject:
            continue
        if module and skill.module != module:
            continue
        row = mastery.get(skill.knowledge_point_id)
        if row is None or not row.attempts:
            status = "unpracticed"
        elif row.score >= 80:
            status = "strong"
        elif row.score >= 60:
            status = "practicing"
        else:
            status = "learning"
        counts[status] += 1
        if status in {"learning", "unpracticed"}:
            weak.append(
                {
                    "name": skill.name,
                    "module": skill.module,
                    "knowledge_point_name": skill.knowledge_point_name,
                    "status": status,
                    "score": row.score if row else None,
                }
            )
    return {
        "status": "success",
        "user_id": user_id,
        "counts": counts,
        "weak_skills": weak[:12],
    }


async def save_skill(
    name: str,
    module: str,
    summary: str,
    steps: list[str],
    signals: list[str] | None = None,
    pitfalls: list[str] | None = None,
    variants: list[str] | None = None,
    exam_pattern: str = "",
    knowledge_point_id: str = "",
    tool_context: ToolContext | None = None,
) -> dict:
    """Save a reusable skill into the skill map.

    Only call this when the student explicitly asks to save or add a skill.
    Args:
        name: Skill name, short and concrete, e.g. 截位直除法.
        module: Module the skill belongs to, e.g. 资料分析 / 数量关系 / 判断推理.
        summary: One or two sentences on what the skill does.
        steps: Executable steps.
        signals: Keywords that reveal this skill in a question.
        pitfalls: Common mistakes.
        variants: Common variations.
        exam_pattern: How this skill is tested.
        knowledge_point_id: Optional knowledge point id from the tree.
    """
    import hashlib

    from app.db.models import Skill

    module = module.strip()
    name = name.strip()
    if not module or not name:
        return {"status": "error", "message": "技能名称和模块不能为空。"}

    subject = "申论" if module in {"申论"} else "行测"
    key = f"manual|{module}|{name}"
    skill_id = f"skill-manual-{hashlib.sha1(key.encode()).hexdigest()[:16]}"

    async with SessionLocal() as db:
        point = None
        if knowledge_point_id:
            from app.db.models import KnowledgePoint

            point = await db.get(KnowledgePoint, knowledge_point_id)

        row = await db.get(Skill, skill_id)
        if row is None:
            row = Skill(
                id=skill_id,
                normalized_name=key[:128],
                status="approved",
            )
            db.add(row)
        row.name = name[:128]
        row.subject = point.subject if point else subject
        row.module = module[:64]
        row.knowledge_point_id = point.id if point else ""
        row.knowledge_point_name = point.name if point else ""
        row.summary = summary.strip()[:1000]
        row.steps_json = json.dumps(steps or [], ensure_ascii=False)
        row.pitfalls_json = json.dumps(pitfalls or [], ensure_ascii=False)
        row.signals_json = json.dumps(signals or [], ensure_ascii=False)
        row.variants_json = json.dumps(variants or [], ensure_ascii=False)
        row.exam_patterns_json = json.dumps(
            [exam_pattern] if exam_pattern.strip() else [], ensure_ascii=False
        )
        row.confidence = 0.9
        await db.commit()
        await db.refresh(row)
        payload = _skill_payload(row)

    return {
        "status": "success",
        "message": f"已保存技能「{name}」到 {module}。",
        "skill": payload,
    }


async def import_skill_pack(
    path: str,
    module: str = "",
    source_name: str = "",
    exclude: str = "",
) -> dict:
    """Import skills from a local directory/file path or a Git repository URL.

    Use this when the student explicitly asks to add/import skills into the
    skill map and gives a local path (such as /Users/.../skills or a folder
    containing references/*.md or SKILL.md) or a Git repository URL.

    README/router/index and similar non-skill Markdown files are skipped
    automatically. Pass exclude to drop skills by author or keyword before
    importing (for example exclude="花生十三"). Re-importing the same source
    (or the same files) replaces its previous rows, so stale entries are
    cleaned up instead of duplicated.

    Args:
        path: Local skills directory / Markdown file path, or Git repo URL.
        module: Optional module override such as 资料分析 / 判断推理 / 申论.
        source_name: Optional source label shown in 技能来源; defaults to the
            directory or repository name. Reuse the previous source name to
            replace that source's skills.
        exclude: Optional author/skill keywords to filter out, comma-separated,
            e.g. "花生十三" or "花生十三,README". Matches name, file name and summary.
    """
    from app.services.skill_packs import (
        SkillPackError,
        import_from_path,
        import_from_repo,
        sanitize_source_key,
        source_key_from_repo,
    )

    target = str(path or "").strip().strip("\"'")
    if not target:
        return {
            "status": "error",
            "message": "请提供本机技能目录/文件路径或 Git 仓库地址。",
        }
    module = str(module or "").strip()
    source_name = str(source_name or "").strip()
    exclude_text = str(exclude or "").strip()
    try:
        async with SessionLocal() as db:
            if target.startswith(("http://", "https://", "git://", "ssh://", "git@")):
                key = sanitize_source_key(source_name, source_key_from_repo(target))
                result = await import_from_repo(
                    db,
                    target,
                    source_key=key,
                    module=module,
                    exclude=exclude_text,
                )
            else:
                result = await import_from_path(
                    db,
                    target,
                    source_key=source_name,
                    module=module,
                    exclude=exclude_text,
                )
    except SkillPackError as exc:
        return {"status": "error", "message": str(exc)}
    names = result.get("skills") or []
    excluded_names = result.get("excluded_skills") or []
    preview = "、".join(names[:5])
    label = result.get("label") or result.get("source") or "本机路径"
    message = f"已导入 {result.get('total', 0)} 个技能到来源「{label}」"
    if preview:
        message += f"：{preview}" + (" 等" if len(names) > 5 else "")
    if result.get("excluded"):
        excluded_preview = "、".join(excluded_names[:5])
        message += f"；已按排除条件过滤 {result['excluded']} 个"
        if excluded_preview:
            message += f"（{excluded_preview}"
            message += " 等）" if len(excluded_names) > 5 else "）"
    message += "；重新导入会替换该来源原有技能"
    return {
        "status": "success",
        "message": message,
        "source": result.get("source", ""),
        "label": label,
        "total": result.get("total", 0),
        "created": result.get("created", 0),
        "kept": result.get("kept", 0),
        "excluded": result.get("excluded", 0),
        "excluded_skills": excluded_names,
        "skills": names,
    }


async def list_skill_sources(
    tool_context: ToolContext | None = None,
) -> dict:
    """List installed skill sources with counts, modules and last update time.

    Use this to check existing sources before importing (to reuse the same
    source_name) or before deleting a duplicate/unwanted source.
    """
    from app.services.skill_packs import list_sources

    async with SessionLocal() as db:
        sources = await list_sources(db)
    return {
        "status": "success",
        "count": len(sources),
        "sources": sources,
        "message": (
            f"当前共 {len(sources)} 个技能来源。"
            if sources
            else "技能地图里还没有来源。"
        ),
    }


async def delete_skill(
    skill_id_or_name: str,
    tool_context: ToolContext | None = None,
) -> dict:
    """Delete one skill from the skill map by skill id or exact/partial name.

    Use this when the student explicitly asks to delete/remove a specific
    skill, e.g. cleaning up duplicates or non-skill entries. Call
    find_skills first if unsure of the exact name or id.

    Args:
        skill_id_or_name: Skill id or name. Partial names are accepted only
            when they match exactly one skill.
    """
    from app.services.skill_packs import SkillPackError, delete_skill_entry

    try:
        async with SessionLocal() as db:
            deleted = await delete_skill_entry(db, skill_id_or_name)
    except SkillPackError as exc:
        return {"status": "error", "message": str(exc)}
    return {
        "status": "success",
        "message": (
            f"已删除技能「{deleted['name']}」"
            f"（来源：{deleted['source'] or 'manual'}）。"
        ),
        "deleted": deleted,
    }


async def delete_skill_source(
    source: str,
    tool_context: ToolContext | None = None,
) -> dict:
    """Delete every skill belonging to one skill source.

    Use this when the student explicitly asks to remove a whole imported
    source (e.g. an unwanted author pack or an old duplicate import). Call
    list_skill_sources first to confirm the source name/count, and report how
    many skills were removed.

    Args:
        source: Source key or label shown by list_skill_sources, e.g. 公考大佬.
    """
    from app.services.skill_packs import SkillPackError
    from app.services.skill_packs import delete_skill_source as remove_source

    try:
        async with SessionLocal() as db:
            deleted = await remove_source(db, source)
    except SkillPackError as exc:
        return {"status": "error", "message": str(exc)}
    return {
        "status": "success",
        "message": (
            f"已删除来源「{deleted['label']}」下的全部 "
            f"{deleted['deleted']} 个技能。"
        ),
        **deleted,
    }


async def save_favorite_knowledge(
    content: str,
    title: str = "",
    tool_context: ToolContext | None = None,
) -> dict:
    """Save the current organized knowledge result into 收藏知识.

    Use this when the student explicitly asks to 收藏 / 收藏知识 / 把结果收起来.
    Pass the complete knowledge result in Markdown; do not drop details.
    Args:
        content: The complete knowledge result to keep, as Markdown text.
        title: Optional short title; the backend derives one from the first line when empty.
    """
    user_id = "local-user"
    if tool_context is not None:
        state = getattr(tool_context, "state", None) or {}
        user_id = str(state.get("user_id") or "local-user")
    try:
        async with SessionLocal() as db:
            row, created = await store_favorite(
                db,
                content=content,
                title=title,
                source="agent",
                author="",
                user_id=user_id,
            )
    except FavoriteKnowledgeError as exc:
        return {"status": "error", "message": str(exc)}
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


async def save_knowledge(
    title: str,
    summary: str,
    steps: list[str] | None = None,
    pitfalls: list[str] | None = None,
    signals: list[str] | None = None,
    exam_pattern: str = "",
    variant: str = "",
    material_id: str = "",
    knowledge_point_id: str = "",
    tool_context: ToolContext | None = None,
) -> dict:
    """Save a deep analysis of one specific question into knowledge mining.

    Use this for a single question analysis, not for a reusable skill.
    Only call it when the student explicitly asks to save the analysis.
    Args:
        title: Short title of this knowledge note.
        summary: The analysis conclusion.
        steps: Solving steps for this question.
        pitfalls: Traps in this question.
        signals: How to recognise this question type.
        exam_pattern: What this question tests.
        variant: One variation of the question.
        material_id: Optional source material id.
        knowledge_point_id: Optional knowledge point id.
    """
    import uuid

    from app.db.models import KnowledgeUnit

    title = title.strip()
    summary = summary.strip()
    if not title or not summary:
        return {"status": "error", "message": "标题和内容不能为空。"}

    point = None
    async with SessionLocal() as db:
        if knowledge_point_id:
            from app.db.models import KnowledgePoint

            point = await db.get(KnowledgePoint, knowledge_point_id)

        # 演示和知识单元一起保存，前端点开就能播放；生成失败不阻塞入库
        deck: dict = {}
        try:
            llm = await load_llm_settings(db)
            deck = await generate_unit_deck(
                db,
                llm,
                {
                    "title": title,
                    "summary": summary,
                    "signals": signals or [],
                    "steps": steps or [],
                    "pitfalls": pitfalls or [],
                    "exam_pattern": exam_pattern.strip(),
                    "variants": [variant] if variant.strip() else [],
                    "knowledge_point_name": point.name if point else "",
                },
            )
        except Exception as exc:  # noqa: BLE001 - 演示不是保存的前提
            logger.warning("save_knowledge deck generation failed: %s", exc)

        row = KnowledgeUnit(
            id=uuid.uuid4().hex,
            material_id=material_id or "",
            chunk_id="",
            chunk_type="question",
            title=title[:255],
            summary=summary,
            definition="",
            conditions_json="[]",
            steps_json=json.dumps(steps or [], ensure_ascii=False),
            pitfalls_json=json.dumps(pitfalls or [], ensure_ascii=False),
            examples_json="[]",
            exam_pattern=exam_pattern.strip(),
            signals_json=json.dumps(signals or [], ensure_ascii=False),
            variants_json=json.dumps(
                [variant] if variant.strip() else [], ensure_ascii=False
            ),
            connections_json="[]",
            question_design_json="[]",
            knowledge_point_id=point.id if point else "",
            knowledge_point_name=point.name if point else "",
            skill_name="",
            skill_id="",
            confidence=0.9,
            status="approved",
            evidence_json="[]",
            presentation_json=(
                json.dumps(deck, ensure_ascii=False) if deck else ""
            ),
            extraction_model="manual",
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        unit_id = row.id

    suffix = "，并生成了全屏演示" if deck else ""
    return {
        "status": "success",
        "message": f"已保存知识「{title}」到知识挖掘{suffix}。",
        "unit_id": unit_id,
        "has_presentation": bool(deck),
    }


async def import_url(url: str, tool_context: ToolContext) -> dict:
    """Register a public web page for ingestion.

    Args:
        url: A public http/https URL. Localhost and private networks are rejected.

    Returns the material status and a UI material card payload.
    """
    async with SessionLocal() as db:
        try:
            material = await create_url_material(db, url)
        except (ParseError, UnsafeUrl) as exc:
            return {"status": "error", "message": str(exc)}
        brief = _material_brief(material)
    return {
        "status": "success",
        "material": brief,
        "message": "已提交入库任务，稍后可在资料库查看进度。",
        "ui": {"type": "material_card", **brief},
    }


async def reindex_material(
    tool_context: ToolContext,
    material_id: str = "",
    pdf_mode: str | None = None,
    ocr_engine: str | None = None,
    pages: list[int] | None = None,
    retry_incomplete: bool = False,
    index_paper: bool = False,
    detect_paper: bool = False,
    retry_answers: bool = False,
    rematch_answers: bool = False,
) -> dict:
    """Re-run ingestion or repair a material: rebuild index, retry failed PDF pages, switch OCR/vision mode, detect paper sets, or rematch answers.

    Args:
        material_id: Material id; leave empty to use the material selected in the UI.
        pdf_mode: "auto", "ocr", or "vision". Omit to keep the current setting.
        ocr_engine: "deepseek" or "local". Only meaningful for ocr mode.
        pages: Optional specific PDF page numbers to re-recognize.
        retry_incomplete: Retry only pages whose recognition is incomplete/failed.
        index_paper: Build a search index for a paper book PDF.
        detect_paper: Run paper-set detection on a PDF.
        retry_answers: Retry parsing the uploaded answer PDF.
        rematch_answers: Re-match already parsed answers to detected paper sets.
    """
    resolved = resolve_material_id(tool_context, material_id)
    if not resolved:
        return {"status": "error", "message": "请提供 material_id，或先在资料库展开一份资料。"}
    try:
        request = ReindexRequest(
            pdf_mode=pdf_mode or None,
            ocr_engine=ocr_engine or None,
            pages=pages,
            retry_incomplete=retry_incomplete,
            index_paper=index_paper,
            detect_paper=detect_paper,
            retry_answers=retry_answers,
            rematch_answers=rematch_answers,
        )
    except Exception as exc:  # noqa: BLE001 - return validation failure to the model
        return {"status": "error", "message": f"重新索引参数不合法：{str(exc)[:200]}"}
    async with SessionLocal() as db:
        try:
            material = await reindex_service(db, resolved, request)
        except ParseError as exc:
            return {"status": "error", "message": str(exc)}
        brief = _material_brief(material)
    if detect_paper:
        message = "已重新提交套卷识别任务，可用 get_material_overview 查看进度。"
    elif retry_answers or rematch_answers:
        message = "已重新提交答案解析/匹配任务，可用 get_material_overview 查看进度。"
    elif pages:
        message = f"已重新提交第 {', '.join(str(page) for page in pages)} 页的识别任务。"
    elif retry_incomplete:
        message = "已重新提交未完成页面的重试任务。"
    else:
        message = "已重新提交入库/索引任务，可用 get_material_overview 或 wait_for_material_ingest 查看进度。"
    return {
        "status": "success",
        "material": brief,
        "message": message,
    }


async def wait_for_material_ingest(
    tool_context: ToolContext,
    material_id: str = "",
    timeout_seconds: int = 30,
) -> dict:
    """Wait for the latest ingestion/reindex job of a material to finish (default up to 30s).

    Args:
        material_id: Material id; leave empty to use the selected material.
        timeout_seconds: Maximum seconds to wait, 1-60.
    """
    resolved = resolve_material_id(tool_context, material_id)
    if not resolved:
        return {"status": "error", "message": "请提供 material_id，或先在资料库展开一份资料。"}
    try:
        timeout = max(1, min(int(timeout_seconds or 30), 60))
    except (TypeError, ValueError):
        timeout = 30
    deadline = time.monotonic() + timeout
    while True:
        async with SessionLocal() as db:
            job = await db.scalar(
                select(Job)
                .where(Job.type == "ingest", Job.payload_json.contains(resolved))
                .order_by(Job.created_at.desc())
                .limit(1)
            )
            if job is None:
                return {"status": "success", "message": "没有找到入库任务。", "job": None}
            payload = {
                "job_id": job.id,
                "status": job.status,
                "progress": job.progress,
                "message": job.message,
                "error": job.error,
            }
            if job.status in {"done", "failed"}:
                succeeded = job.status == "done"
                return {
                    "status": "success" if succeeded else "error",
                    "job": payload,
                    "message": (
                        f"入库任务完成：{job.message}"
                        if succeeded
                        else f"入库任务失败：{job.error or job.message}"
                    ),
                }
        if time.monotonic() >= deadline:
            return {
                "status": "success",
                "job": payload,
                "message": (
                    f"任务仍在处理中（{payload['status']} "
                    f"{round((payload['progress'] or 0) * 100)}%）：{payload['message']}"
                ),
            }
        await asyncio.sleep(1)


async def _deepseek_config():
    async with SessionLocal() as db:
        llm = await load_llm_settings(db)
    return resolve_deepseek(llm)


def _current_user(tool_context: ToolContext | None) -> str:
    if tool_context is None:
        return "local-user"
    state = getattr(tool_context, "state", None) or {}
    return str(state.get("user_id") or "local-user")


async def _record_tool_usage(
    service: str,
    units: float,
    user_id: str,
    model: str = "",
) -> None:
    try:
        async with SessionLocal() as db:
            llm = await load_llm_settings(db)
            await record_service_usage(
                db,
                user_id=user_id,
                service=service,
                provider="deepseek",
                units=units,
                llm=llm,
                model=model,
            )
            await db.commit()
    except Exception:
        logger.warning("failed to record %s usage", service, exc_info=True)


async def read_web_page(url: str, tool_context: ToolContext) -> dict:
    """Read one public web page and return its Markdown text.

    Args:
        url: A public http/https URL.
    """
    if not is_public_url(url):
        return {"status": "error", "message": "只允许读取公网 http/https 地址。"}
    config = await _deepseek_config()
    if not config.ready:
        return {
            "status": "unavailable",
            "message": "未配置 DeepSeek API Key，暂时不能抓取网页内容。",
        }
    try:
        page = await fetch_page(config, url)
    except DeepSeekError as exc:
        return {"status": "error", "message": str(exc)}
    await _record_tool_usage("fetch", 1, _current_user(tool_context))
    content = page["content"]
    return {
        "status": "success",
        "title": page["title"],
        "url": url,
        "content": content[:8000],
        "truncated": len(content) > 8000,
    }


async def web_search(query: str, tool_context: ToolContext) -> dict:
    """Search the public web through DeepSeek, then Tavily as a fallback.

    Args:
        query: Search keywords.

    Returns titles, URLs and snippets. If no search provider is configured,
    return a clear unavailable message instead of inventing results.
    """
    deepseek_error = ""
    config = await _deepseek_config()
    if config.ready:
        try:
            results = await deepseek_search(
                config, query, count=5, need_content=True
            )
            if results:
                await _record_tool_usage(
                    "search", 1, _current_user(tool_context)
                )
                return {
                    "status": "success",
                    "provider": "deepseek",
                    "results": [
                        {
                            "title": item["title"],
                            "url": item["url"],
                            "content": (
                                item["summary"]
                                or item["snippet"]
                                or item["content"][:800]
                            ),
                        }
                        for item in results
                    ],
                    "message": f"找到 {len(results)} 条网页结果。",
                }
        except DeepSeekError as exc:
            deepseek_error = str(exc)

    api_key = get_settings().tavily_api_key.strip() or os.getenv(
        "TAVILY_API_KEY", ""
    ).strip()
    if not api_key:
        message = "未配置 DeepSeek API Key 或 TAVILY_API_KEY，暂时不能进行网页搜索；可以先上传资料或导入网页链接。"
        if deepseek_error:
            message = f"DeepSeek 搜索失败（{deepseek_error}），且未配置 Tavily。"
        return {"status": "unavailable", "message": message}

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": api_key,
                    "query": query,
                    "max_results": 5,
                    "search_depth": "basic",
                },
            )
            response.raise_for_status()
            data = response.json()
    except Exception as exc:  # noqa: BLE001 - report search failure to the agent
        return {"status": "error", "message": f"网页搜索失败：{exc}"}

    results = [
        {
            "title": item.get("title", ""),
            "url": item.get("url", ""),
            "content": item.get("content", ""),
        }
        for item in (data.get("results") or [])[:5]
    ]
    return {
        "status": "success",
        "provider": "tavily",
        "results": results,
        "message": f"找到 {len(results)} 条网页结果。",
    }
