import hashlib
import json
import logging
import re
import uuid
from datetime import UTC, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Job,
    KnowledgePoint,
    KnowledgeUnit,
    Material,
    Skill,
    SkillMastery,
    utcnow,
)
from app.db.session import get_db
from app.rag.index import get_knowledge_card, list_knowledge_tree
from app.schemas.favorites import (
    FavoriteKnowledgeCreate,
    FavoriteKnowledgeOut,
)
from app.schemas.materials import (
    KnowledgeCardOut,
    KnowledgeNode,
    KnowledgePresentationOut,
    KnowledgeUnitCreate,
    KnowledgeUnitOut,
    KnowledgeUnitUpdate,
    SkillOut,
    SkillUpdate,
)
from app.services.analytics import load_mastery_items
from app.services.favorite_knowledge import (
    FavoriteKnowledgeError,
    delete_favorite,
    get_favorite,
    list_favorites,
    save_favorite,
)
from app.services.knowledge_deck import (
    DeckNotConfigured,
    generate_unit_deck,
)
from app.services.knowledge_deck_html import (
    render_empty_presentation_html,
    render_presentation_html,
)
from app.services.question_extraction import start_knowledge_extraction
from app.services.settings_service import load_llm_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

VALID_STATUS = {"draft", "approved", "rejected"}


def _list(value: str) -> list:
    try:
        parsed = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []


def _presentation(unit: KnowledgeUnit) -> dict | None:
    raw = (unit.presentation_json or "").strip()
    if not raw or raw == "{}":
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict) and payload.get("slides"):
        return payload
    return None


def _deck_input(unit: KnowledgeUnit) -> dict:
    return {
        "title": unit.title,
        "summary": unit.summary,
        "definition": unit.definition,
        "signals": _list(unit.signals_json),
        "conditions": _list(unit.conditions_json),
        "steps": _list(unit.steps_json),
        "pitfalls": _list(unit.pitfalls_json),
        "examples": _list(unit.examples_json),
        "exam_pattern": unit.exam_pattern,
        "variants": _list(unit.variants_json),
        "question_design": _list(unit.question_design_json),
        "connections": _list(unit.connections_json),
        "knowledge_point_name": unit.knowledge_point_name,
        "skill_name": unit.skill_name,
        "evidence": _list(unit.evidence_json),
    }


def _unit_out(unit: KnowledgeUnit) -> KnowledgeUnitOut:
    presentation_json = (unit.presentation_json or "").strip()
    return KnowledgeUnitOut(
        id=unit.id,
        material_id=unit.material_id,
        chunk_id=unit.chunk_id,
        chunk_type=unit.chunk_type,
        title=unit.title,
        summary=unit.summary,
        definition=unit.definition,
        conditions=_list(unit.conditions_json),
        steps=_list(unit.steps_json),
        pitfalls=_list(unit.pitfalls_json),
        examples=_list(unit.examples_json),
        exam_pattern=unit.exam_pattern,
        signals=_list(unit.signals_json),
        variants=_list(unit.variants_json),
        connections=_list(unit.connections_json),
        question_design=_list(unit.question_design_json),
        knowledge_point_id=unit.knowledge_point_id,
        knowledge_point_name=unit.knowledge_point_name,
        skill_name=unit.skill_name,
        skill_id=unit.skill_id,
        proposed_knowledge_point=unit.proposed_knowledge_point,
        proposed_parent_id=unit.proposed_parent_id,
        proposed_reason=unit.proposed_reason,
        confidence=unit.confidence,
        status=unit.status,
        evidence=_list(unit.evidence_json),
        has_presentation=bool(
            presentation_json and presentation_json != "{}"
        ),
        extraction_model=unit.extraction_model,
        created_at=unit.created_at,
        updated_at=unit.updated_at,
    )


_SKILL_NAME_RE = re.compile(r"[\s，。；、：:（）()【】\[\]·,.;!?！？]+")


def _normalize_skill_name(name: str) -> str:
    return _SKILL_NAME_RE.sub("", name or "").lower()[:80]


def _skill_origin(skill: Skill) -> str:
    """自建=手动新增；抽取=从资料自动抽取；导入=从技能来源安装的技能包。"""
    source = (skill.source or "manual").strip().lower()
    if source in {"", "manual"}:
        return "manual"
    if source == "extraction":
        return "extracted"
    return "imported"


def _source_label(skill: Skill) -> str:
    from app.services.skill_packs import skill_source_label

    return skill_source_label(skill.source or "manual", skill.source_ref or "")


def _skill_out(skill: Skill) -> SkillOut:
    return SkillOut(
        id=skill.id,
        name=skill.name,
        normalized_name=skill.normalized_name,
        subject=skill.subject,
        module=skill.module,
        knowledge_point_id=skill.knowledge_point_id,
        knowledge_point_name=skill.knowledge_point_name,
        summary=skill.summary,
        conditions=_list(skill.conditions_json),
        steps=_list(skill.steps_json),
        pitfalls=_list(skill.pitfalls_json),
        examples=_list(skill.examples_json),
        exam_patterns=_list(skill.exam_patterns_json),
        signals=_list(skill.signals_json),
        variants=_list(skill.variants_json),
        connections=_list(skill.connections_json),
        question_design=_list(skill.question_design_json),
        difficulty=skill.difficulty,
        source_unit_ids=_list(skill.source_unit_ids_json),
        source=skill.source,
        source_ref=skill.source_ref,
        origin=_skill_origin(skill),
        source_label=_source_label(skill),
        confidence=skill.confidence,
        status=skill.status,
        created_at=skill.created_at,
        updated_at=skill.updated_at,
    )


@router.get("/favorites", response_model=list[FavoriteKnowledgeOut])
async def knowledge_favorites(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
    query: str = "",
    limit: int = 100,
) -> list[FavoriteKnowledgeOut]:
    rows = await list_favorites(
        db, user_id=user_id, query=query, limit=limit
    )
    return [FavoriteKnowledgeOut.model_validate(row) for row in rows]


@router.post("/favorites", response_model=FavoriteKnowledgeOut)
async def create_favorite_knowledge(
    payload: FavoriteKnowledgeCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FavoriteKnowledgeOut:
    try:
        row, created = await save_favorite(
            db,
            content=payload.content,
            title=payload.title,
            source=payload.source,
            author=payload.author,
            session_id=payload.session_id,
            message_id=payload.message_id,
            user_id=payload.user_id,
        )
    except FavoriteKnowledgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    out = FavoriteKnowledgeOut.model_validate(row)
    out.duplicate = not created
    return out


@router.get(
    "/favorites/{favorite_id}", response_model=FavoriteKnowledgeOut
)
async def favorite_knowledge_detail(
    favorite_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
) -> FavoriteKnowledgeOut:
    row = await get_favorite(db, favorite_id, user_id=user_id)
    if row is None:
        raise HTTPException(status_code=404, detail="收藏知识不存在。")
    return FavoriteKnowledgeOut.model_validate(row)


@router.delete("/favorites/{favorite_id}")
async def remove_favorite_knowledge(
    favorite_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
) -> dict:
    if not await delete_favorite(db, favorite_id, user_id=user_id):
        raise HTTPException(status_code=404, detail="收藏知识不存在。")
    return {"ok": True}


@router.get("/tree", response_model=list[KnowledgeNode])
async def knowledge_tree(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[KnowledgeNode]:
    return [KnowledgeNode(**node) for node in await list_knowledge_tree(db)]


@router.get("/cards/{kp_id}", response_model=KnowledgeCardOut)
async def knowledge_card(
    kp_id: str, db: Annotated[AsyncSession, Depends(get_db)]
) -> KnowledgeCardOut:
    data = await get_knowledge_card(db, kp_id)
    if data is None:
        raise HTTPException(status_code=404, detail="知识点不存在。")
    return KnowledgeCardOut(**data)


@router.get("/units", response_model=list[KnowledgeUnitOut])
async def knowledge_units(
    db: Annotated[AsyncSession, Depends(get_db)],
    status: str = "",
    material_id: str = "",
    knowledge_point_id: str = "",
    has_proposal: bool = False,
    limit: int = 100,
) -> list[KnowledgeUnitOut]:
    statement = select(KnowledgeUnit).order_by(
        KnowledgeUnit.created_at.desc()
    )
    if status:
        statement = statement.where(KnowledgeUnit.status == status)
    if material_id:
        statement = statement.where(KnowledgeUnit.material_id == material_id)
    if knowledge_point_id:
        statement = statement.where(
            KnowledgeUnit.knowledge_point_id == knowledge_point_id
        )
    if has_proposal:
        statement = statement.where(
            KnowledgeUnit.proposed_knowledge_point != ""
        )
    rows = (
        await db.execute(statement.limit(max(1, min(limit, 300))))
    ).scalars()
    return [_unit_out(unit) for unit in rows]


@router.get(
    "/units/{unit_id}/presentation",
    response_model=KnowledgePresentationOut,
)
async def get_unit_presentation(
    unit_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> KnowledgePresentationOut:
    unit = await db.get(KnowledgeUnit, unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="知识单元不存在。")
    payload = _presentation(unit)
    return KnowledgePresentationOut(
        unit_id=unit.id,
        presentation=payload,
        model=str(payload.get("model") or "") if payload else "",
    )


_DECK_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "base-uri 'none'; "
    "form-action 'none'"
)


@router.get(
    "/units/{unit_id}/presentation.html",
    response_class=HTMLResponse,
)
async def unit_presentation_page(
    unit_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> HTMLResponse:
    """供 iOS WKWebView 打开的自包含全屏演示页。"""
    unit = await db.get(KnowledgeUnit, unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="知识单元不存在。")
    payload = _presentation(unit)
    if payload is None:
        return HTMLResponse(render_empty_presentation_html(unit.title))
    return HTMLResponse(
        render_presentation_html(unit.title, payload),
        headers={"Content-Security-Policy": _DECK_CSP},
    )


@router.post(
    "/units/{unit_id}/presentation",
    response_model=KnowledgePresentationOut,
)
async def build_unit_presentation(
    unit_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> KnowledgePresentationOut:
    """重新生成单个知识单元的演示（旧数据或生成失败时用）。"""
    unit = await db.get(KnowledgeUnit, unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="知识单元不存在。")
    llm = await load_llm_settings(db)
    try:
        deck = await generate_unit_deck(db, llm, _deck_input(unit))
    except DeckNotConfigured as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("unit presentation failed: %s", exc)
        raise HTTPException(
            status_code=502, detail=f"演示生成失败：{str(exc)[:200]}"
        ) from exc
    unit.presentation_json = json.dumps(deck, ensure_ascii=False)
    await db.commit()
    return KnowledgePresentationOut(
        unit_id=unit.id,
        presentation=deck,
        model=str(deck.get("model") or ""),
    )


@router.post("/units", response_model=KnowledgeUnitOut)
async def create_knowledge_unit(
    payload: KnowledgeUnitCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> KnowledgeUnitOut:
    """手动新增一条知识挖掘记录（不依赖任何资料）。

    这是对话之外的第二条录入路径：做题后想自己整理一条分析，直接在
    知识挖掘页填，不必回对话让答疑老师代劳。
    """
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="标题不能为空。")

    # 手动录入同样在保存时生成演示；失败不影响这条记录
    deck: dict = {}
    try:
        llm = await load_llm_settings(db)
        deck = await generate_unit_deck(
            db,
            llm,
            {
                "title": title,
                "summary": payload.summary,
                "definition": payload.definition,
                "signals": payload.signals,
                "conditions": payload.conditions,
                "steps": payload.steps,
                "pitfalls": payload.pitfalls,
                "examples": payload.examples,
                "exam_pattern": payload.exam_pattern,
                "variants": payload.variants,
                "knowledge_point_name": payload.knowledge_point_name,
            },
        )
    except Exception as exc:  # noqa: BLE001 - 演示不是保存的前提
        logger.warning("manual unit deck generation failed: %s", exc)

    unit = KnowledgeUnit(
        id=uuid.uuid4().hex,
        material_id=None,
        chunk_id=None,
        chunk_type="manual",
        title=title[:255],
        summary=payload.summary,
        definition=payload.definition,
        conditions_json=json.dumps(payload.conditions, ensure_ascii=False),
        steps_json=json.dumps(payload.steps, ensure_ascii=False),
        pitfalls_json=json.dumps(payload.pitfalls, ensure_ascii=False),
        examples_json=json.dumps(payload.examples, ensure_ascii=False),
        exam_pattern=payload.exam_pattern,
        signals_json=json.dumps(payload.signals, ensure_ascii=False),
        variants_json=json.dumps(payload.variants, ensure_ascii=False),
        knowledge_point_id=payload.knowledge_point_id,
        knowledge_point_name=payload.knowledge_point_name,
        status="draft",
        presentation_json=(
            json.dumps(deck, ensure_ascii=False) if deck else ""
        ),
    )
    db.add(unit)
    await db.commit()
    await db.refresh(unit)
    return _unit_out(unit)


@router.patch("/units/{unit_id}", response_model=KnowledgeUnitOut)
async def update_knowledge_unit(
    unit_id: str,
    payload: KnowledgeUnitUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> KnowledgeUnitOut:
    unit = await db.get(KnowledgeUnit, unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="知识单元不存在。")

    data = payload.model_dump(exclude_unset=True)
    status = data.pop("status", None)
    if status is not None:
        if status not in VALID_STATUS:
            raise HTTPException(status_code=400, detail="状态不合法。")
        unit.status = status
    for field in ("title", "summary", "definition", "exam_pattern"):
        if field in data and data[field] is not None:
            setattr(unit, field, str(data[field]))
    for field, column in (
        ("conditions", "conditions_json"),
        ("steps", "steps_json"),
        ("pitfalls", "pitfalls_json"),
        ("examples", "examples_json"),
        ("signals", "signals_json"),
        ("variants", "variants_json"),
        ("connections", "connections_json"),
        ("question_design", "question_design_json"),
    ):
        if field in data and data[field] is not None:
            setattr(
                unit,
                column,
                json.dumps(data[field], ensure_ascii=False),
            )
    if "knowledge_point_id" in data and data["knowledge_point_id"] is not None:
        kp_id = str(data["knowledge_point_id"]).strip()
        point = await db.get(KnowledgePoint, kp_id)
        if point is None:
            raise HTTPException(status_code=400, detail="知识点不存在。")
        unit.knowledge_point_id = point.id
        unit.knowledge_point_name = point.name
    elif (
        "knowledge_point_name" in data
        and data["knowledge_point_name"] is not None
    ):
        unit.knowledge_point_name = str(data["knowledge_point_name"])

    if data:
        # 内容改过，旧演示就过期了；下次点「演示」时按新内容重新生成
        unit.presentation_json = ""

    await db.commit()
    await db.refresh(unit)
    return _unit_out(unit)


@router.get("/skills", response_model=list[SkillOut])
async def skills(
    db: Annotated[AsyncSession, Depends(get_db)],
    status: str = "",
    knowledge_point_id: str = "",
    limit: int = 100,
) -> list[SkillOut]:
    statement = select(Skill).order_by(Skill.updated_at.desc())
    if status:
        statement = statement.where(Skill.status == status)
    if knowledge_point_id:
        statement = statement.where(
            Skill.knowledge_point_id == knowledge_point_id
        )
    rows = (
        await db.execute(statement.limit(max(1, min(limit, 300))))
    ).scalars()
    return [_skill_out(skill) for skill in rows]


@router.patch("/skills/{skill_id}", response_model=SkillOut)
async def update_skill(
    skill_id: str,
    payload: SkillUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SkillOut:
    skill = await db.get(Skill, skill_id)
    if skill is None:
        raise HTTPException(status_code=404, detail="技能不存在。")
    data = payload.model_dump(exclude_unset=True)
    status = data.pop("status", None)
    if status is not None:
        if status not in VALID_STATUS:
            raise HTTPException(status_code=400, detail="状态不合法。")
        skill.status = status
    if data.get("name") is not None:
        name = str(data["name"]).strip()
        normalized = _normalize_skill_name(name)
        if not name or not normalized:
            raise HTTPException(status_code=400, detail="技能名称不能为空。")
        conflict = (
            await db.execute(
                select(Skill).where(
                    Skill.normalized_name == normalized,
                    Skill.id != skill.id,
                )
            )
        ).scalar_one_or_none()
        if conflict is not None:
            raise HTTPException(
                status_code=400, detail=f"已有同名技能「{conflict.name}」。"
            )
        skill.name = name[:128]
        skill.normalized_name = normalized
        await db.execute(
            update(SkillMastery)
            .where(SkillMastery.skill_id == skill.id)
            .values(skill_name=skill.name)
        )
    if data.get("summary") is not None:
        skill.summary = str(data["summary"])
    if data.get("difficulty") is not None:
        skill.difficulty = max(1, min(5, int(data["difficulty"])))
    if data.get("knowledge_point_id") is not None:
        point_id = str(data["knowledge_point_id"]).strip()
        if point_id:
            point = await db.get(KnowledgePoint, point_id)
            if point is None:
                raise HTTPException(status_code=400, detail="知识点不存在。")
            skill.knowledge_point_id = point.id
            skill.knowledge_point_name = point.name
            skill.subject = point.subject
            skill.module = point.module
        else:
            skill.knowledge_point_id = ""
            skill.knowledge_point_name = ""
    elif data.get("subject") is not None or data.get("module") is not None:
        subject = (
            str(data["subject"]).strip()
            if data.get("subject") is not None
            else skill.subject
        )
        module = (
            str(data["module"]).strip()
            if data.get("module") is not None
            else skill.module
        )
        moved = subject != skill.subject or module != skill.module
        skill.subject = subject
        skill.module = module
        if moved and skill.knowledge_point_id:
            point = await db.get(KnowledgePoint, skill.knowledge_point_id)
            if (
                point is None
                or point.subject != subject
                or point.module != module
            ):
                skill.knowledge_point_id = ""
                skill.knowledge_point_name = ""
    await db.commit()
    await db.refresh(skill)
    return _skill_out(skill)


@router.delete("/skills/{skill_id}")
async def delete_skill(
    skill_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    skill = await db.get(Skill, skill_id)
    if skill is None:
        raise HTTPException(status_code=404, detail="技能不存在。")
    await db.execute(
        delete(SkillMastery).where(SkillMastery.skill_id == skill.id)
    )
    await db.delete(skill)
    await db.commit()
    return {"status": "success", "id": skill_id}


@router.post("/units/{unit_id}/create-point")
async def create_point_from_unit(
    unit_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    unit = await db.get(KnowledgeUnit, unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="知识单元不存在。")
    name = (unit.proposed_knowledge_point or unit.title).strip()
    if not name:
        raise HTTPException(status_code=400, detail="没有可创建的知识点名称。")
    name = name[:128]

    existing = (
        await db.execute(
            select(KnowledgePoint).where(KnowledgePoint.name == name)
        )
    ).scalar_one_or_none()
    parent = await db.get(KnowledgePoint, unit.proposed_parent_id) if unit.proposed_parent_id else None
    if existing is None:
        if parent is None:
            raise HTTPException(
                status_code=400,
                detail="找不到建议的父级知识点，请先在知识树中补全。",
            )
        point_id = f"kp-{hashlib.sha1(name.encode()).hexdigest()[:12]}"
        existing = KnowledgePoint(
            id=point_id,
            parent_id=parent.id,
            name=name,
            subject=parent.subject,
            module=parent.module,
            description=unit.proposed_reason or unit.summary[:300],
            keywords_json=json.dumps([name], ensure_ascii=False),
            level=(parent.level or 1) + 1,
            sort_order=1000,
        )
        db.add(existing)
        await db.flush()

    unit.knowledge_point_id = existing.id
    unit.knowledge_point_name = existing.name
    unit.status = "approved"
    unit.proposed_knowledge_point = ""
    unit.proposed_parent_id = ""
    unit.proposed_reason = ""
    await db.commit()
    await db.refresh(unit)
    return {
        "status": "success",
        "knowledge_point": {
            "id": existing.id,
            "name": existing.name,
            "parent_id": existing.parent_id,
            "subject": existing.subject,
            "module": existing.module,
        },
        "unit": _unit_out(unit).model_dump(),
    }


def _skill_units(
    db: AsyncSession,
    skill: Skill,
    units_by_id: dict[str, KnowledgeUnit],
    materials: dict[str, Material],
) -> list[dict]:
    try:
        source_ids = json.loads(skill.source_unit_ids_json or "[]")
    except json.JSONDecodeError:
        source_ids = []
    result: list[dict] = []
    for unit_id in source_ids[-12:]:
        unit = units_by_id.get(unit_id)
        if unit is None:
            continue
        material = materials.get(unit.material_id)
        result.append(
            {
                "id": unit.id,
                "title": unit.title,
                "summary": unit.summary,
                "material_id": unit.material_id,
                "material_title": material.title if material else "",
                "status": unit.status,
            }
        )
    return result


_MASTERY_LABELS = {
    "unpracticed": "不清楚",
    "learning": "了解",
    "practicing": "会用",
    "strong": "熟练",
    "due": "待复习",
}

_MASTERY_ORDER = {
    "due": 0,
    "learning": 1,
    "unpracticed": 2,
    "practicing": 3,
    "strong": 4,
}


def _mastery_label(status: str) -> str:
    return _MASTERY_LABELS.get(status, "不清楚")


def _skill_mastery_state(row: SkillMastery | None) -> dict:
    if row is None or not row.attempts:
        return {
            "status": "unpracticed",
            "score": None,
            "attempts": 0,
            "correct": 0,
            "due_at": None,
        }
    score = float(row.score or 0)
    status = "strong" if score >= 80 else "practicing" if score >= 60 else "learning"
    due_at = None
    if row.last_practiced is not None:
        last = row.last_practiced
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        interval = 1 if score < 40 else 3 if score < 60 else 7 if score < 80 else 14
        due = last + timedelta(days=interval)
        due_at = due.date().isoformat()
        if due <= utcnow():
            status = "due"
    return {
        "status": status,
        "score": round(score, 1),
        "attempts": row.attempts,
        "correct": row.correct,
        "due_at": due_at,
    }


@router.get("/skill-map")
async def skill_map(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
    origin: str = "",
) -> dict:
    mastery_items = await load_mastery_items(db, user_id)
    mastery_by_kp = {
        item["knowledge_point_id"]: item for item in mastery_items
    }
    skill_mastery_rows = list(
        (
            await db.execute(
                select(SkillMastery).where(SkillMastery.user_id == user_id)
            )
        ).scalars()
    )
    mastery_by_skill = {
        row.skill_id: row for row in skill_mastery_rows
    }
    all_skills = list(
        (
            await db.execute(
                select(Skill)
                .where(Skill.status != "rejected")
                .order_by(Skill.module, Skill.name)
            )
        ).scalars()
    )
    # 板块选项不受来源筛选影响，移动技能时仍能看到全部板块
    module_options = sorted(
        {
            (skill.subject or "未分类", skill.module or "未分类")
            for skill in all_skills
        }
    )
    if origin == "extraction":
        origin = "extracted"
    if origin in {"manual", "imported", "extracted"}:
        skills = [
            skill for skill in all_skills if _skill_origin(skill) == origin
        ]
    else:
        skills = all_skills
    unit_rows = list((await db.execute(select(KnowledgeUnit))).scalars())
    units_by_id = {unit.id: unit for unit in unit_rows}

    groups: dict[tuple[str, str], list[dict]] = {}
    summary = {
        "total": 0,
        "strong": 0,
        "practicing": 0,
        "learning": 0,
        "unpracticed": 0,
        "due": 0,
    }
    for skill in skills:
        mastery = mastery_by_kp.get(skill.knowledge_point_id)
        skill_state = _skill_mastery_state(mastery_by_skill.get(skill.id))
        if skill_state["attempts"]:
            status = skill_state["status"]
            score = skill_state["score"]
            attempts = skill_state["attempts"]
            correct = skill_state["correct"]
            due_at = skill_state["due_at"]
            mastery_source = "skill"
        else:
            status = mastery["status"] if mastery else "unpracticed"
            score = mastery.get("decayed_score") if mastery else None
            attempts = mastery["attempts"] if mastery else 0
            correct = mastery["correct"] if mastery else 0
            due_at = mastery.get("due_at") if mastery else None
            mastery_source = "knowledge_point" if attempts else "none"
        try:
            source_ids = json.loads(skill.source_unit_ids_json or "[]")
        except json.JSONDecodeError:
            source_ids = []
        source_materials = {
            units_by_id[unit_id].material_id
            for unit_id in source_ids
            if unit_id in units_by_id
        }
        item = {
            "id": skill.id,
            "name": skill.name,
            "subject": skill.subject or "未分类",
            "module": skill.module or "未分类",
            "knowledge_point_id": skill.knowledge_point_id,
            "knowledge_point_name": skill.knowledge_point_name,
            "summary": skill.summary,
            "confidence": skill.confidence,
            "difficulty": skill.difficulty,
            "status": skill.status,
            "mastery_status": status,
            "mastery_label": _mastery_label(status),
            "mastery_source": mastery_source,
            "score": score,
            "attempts": attempts,
            "correct": correct,
            "due_at": due_at,
            "source_unit_count": len(source_ids),
            "source_material_count": len(source_materials),
            "origin": _skill_origin(skill),
            "source_label": _source_label(skill),
            "exam_patterns": _list(skill.exam_patterns_json),
            "signals": _list(skill.signals_json),
            "variants": _list(skill.variants_json),
            "question_design": _list(skill.question_design_json),
            "connections": _list(skill.connections_json),
            "steps": _list(skill.steps_json),
            "pitfalls": _list(skill.pitfalls_json),
        }
        groups.setdefault(
            (skill.subject or "未分类", skill.module or "未分类"), []
        ).append(item)
        summary["total"] += 1
        if status in summary:
            summary[status] += 1

    subjects: list[dict] = []
    for (subject, module), items in groups.items():
        module_counts = {
            key: sum(1 for item in items if item["mastery_status"] == key)
            for key in ("strong", "practicing", "learning", "unpracticed", "due")
        }
        scored = [item["score"] for item in items if item["score"] is not None]
        total = len(items)
        # 0–100 健康度：熟练 100、会用 75、了解 50、不清楚 15、待复习 30
        weights = {
            "strong": 100,
            "practicing": 75,
            "learning": 50,
            "unpracticed": 15,
            "due": 30,
        }
        health = round(
            sum(weights[key] * module_counts[key] for key in weights) / total,
            1,
        ) if total else 0.0
        needs_work = (
            module_counts["learning"]
            + module_counts["unpracticed"]
            + module_counts["due"]
        )
        subjects.append(
            {
                "subject": subject,
                "module": module,
                "counts": module_counts,
                "health": health,
                "total": total,
                "needs_work": needs_work,
                "weak_ratio": round(needs_work / total, 3) if total else 0.0,
                "average_score": round(sum(scored) / len(scored), 1)
                if scored
                else None,
                "skills": sorted(
                    items,
                    key=lambda item: (
                        _MASTERY_ORDER.get(item["mastery_status"], 9),
                        item["score"] if item["score"] is not None else 999,
                        item["name"],
                    ),
                ),
            }
        )
    subjects.sort(
        key=lambda item: (item["health"], item["subject"], item["module"])
    )
    weakest = next(
        (
            item
            for item in subjects
            if item["module"] not in {"", "未分类"} and item["needs_work"]
        ),
        None,
    )
    return {
        "user_id": user_id,
        "summary": summary,
        "subjects": subjects,
        "modules": [
            {"subject": subject, "module": module}
            for subject, module in module_options
        ],
        "headline": (
            f"{weakest['subject']} · {weakest['module']} 最需要补："
            f"{weakest['needs_work']} 项技能还没练熟"
            if weakest
            else "所有模块的技能都已练习过。"
        ),
    }


@router.get("/skills/{skill_id}")
async def skill_detail(
    skill_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    skill = await db.get(Skill, skill_id)
    if skill is None:
        raise HTTPException(status_code=404, detail="技能不存在。")
    unit_rows = list((await db.execute(select(KnowledgeUnit))).scalars())
    units_by_id = {unit.id: unit for unit in unit_rows}
    material_rows = list((await db.execute(select(Material))).scalars())
    materials = {material.id: material for material in material_rows}
    return {
        "skill": _skill_out(skill).model_dump(),
        "units": _skill_units(db, skill, units_by_id, materials),
    }


@router.post("/extract/{material_id}")
async def extract_material(
    material_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    material = await db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在。")

    # 长资料按章节覆盖后要跑很多批，同步请求会先被浏览器掐断
    job = await start_knowledge_extraction(db, material_id)
    return {"status": "accepted", "job_id": job.id, "message": job.message}


class SkillPackImportRequest(BaseModel):
    repo: str = ""
    path: str = ""
    module: str = ""
    exclude: str = ""
    use_builtin: bool = False
    source_key: str = ""


@router.get("/extract/jobs/{job_id}")
async def knowledge_extract_job(
    job_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    job = await db.get(Job, job_id)
    if job is None or job.type != "knowledge_extract":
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


@router.get("/skill-sources")
async def skill_sources(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """已安装的技能来源，以及可安装的技能包。"""
    from app.services.skill_packs import known_packs, list_sources

    installed = await list_sources(db)
    packs = known_packs()
    installed_keys = {item["source"] for item in installed}
    for pack in packs:
        pack["installed"] = pack["key"] in installed_keys
    return {"sources": installed, "packs": packs}


@router.post("/skill-sources/import")
async def import_skill_pack(
    payload: SkillPackImportRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """从内置包、Git 仓库或本机技能路径导入技能。"""
    from app.services.skill_packs import (
        SkillPackError,
        import_from_path,
        import_from_repo,
        install_builtin_pack,
        sanitize_source_key,
        source_key_from_repo,
    )

    exclude = payload.exclude.strip()
    try:
        if payload.use_builtin:
            result = await install_builtin_pack(db, exclude=exclude)
        elif payload.repo.strip():
            key = sanitize_source_key(
                payload.source_key,
                source_key_from_repo(payload.repo),
            )
            result = await import_from_repo(
                db,
                payload.repo.strip(),
                source_key=key,
                module=payload.module.strip(),
                exclude=exclude,
            )
        elif payload.path.strip():
            result = await import_from_path(
                db,
                payload.path.strip(),
                source_key=payload.source_key,
                module=payload.module.strip(),
                exclude=exclude,
            )
        else:
            raise HTTPException(
                status_code=400,
                detail="请提供仓库地址、本机技能路径，或选择内置技能包。",
            )
    except SkillPackError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "success", **result}
