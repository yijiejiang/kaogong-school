"""Question-bank review actions shared by the API and DeepSeek Harness tools.

These functions mirror the validation rules used by the question bank editor
so the model cannot bypass answer checks, context checks or exam references.
Heavy multimodal imports stay inside the functions that need them: the MCP
server process must start quickly.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR
from app.db.models import Material, PaperSet, Question
from app.rag.page_images import render_pages
from app.services.answer_key import (
    load_answer_map,
    match_answer_sections,
)
from app.services.paper_images import crop_question
from app.services.paper_set_verification import verified_question_ids
from app.services.question_context import (
    SharedContext,
    context_gap,
    numbered_conditions,
    question_context_gap,
    store_context,
)
from app.services.question_identity import (
    QuestionRevisionConflict,
    question_has_visuals,
    question_is_referenced,
    requires_question_image,
    revise_question,
    text_fingerprint,
)
from app.services.question_validation import answer_choices, answer_payload, check_question


class QuestionReviewError(ValueError):
    def __init__(self, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


def _loads(value: str, default):
    try:
        parsed = json.loads(value or "")
    except json.JSONDecodeError:
        return default
    return parsed


def answer_display(question: Question) -> str:
    answer = _loads(question.answer_json, {})
    value = (
        answer.get("reference" if question.type == "short" else "value")
        if isinstance(answer, dict)
        else None
    )
    if question.type == "multiple":
        return "、".join(answer_choices(value))
    return str(value or "")


def review_reason(question: Question) -> str:
    reason = (
        question_context_gap(question)
        if question.source != "paper_set_original" else ""
    )
    if not reason and question.quality_status == "needs_review":
        _, reason = check_question(
            qtype=question.type,
            stem=question.stem,
            options_json=question.options_json,
            answer_json=question.answer_json,
            rubric_json=question.rubric_json,
        )
    return reason


async def invalidate_set_crop(db: AsyncSession, row: Question) -> None:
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


async def apply_question_update(
    db: AsyncSession,
    question_id: str,
    data: dict,
    *,
    commit: bool = True,
) -> tuple[Question, bool]:
    """Apply the same validation as PATCH /api/questions/{id}.

    Returns ``(question, changed)``. The question may be a new revision row
    when the previous version was referenced by an exam.
    """
    row = await db.get(Question, question_id)
    if row is None:
        raise QuestionReviewError("题目不存在。", status_code=404)
    if row.quality_status in {"source_only", "archived"}:
        raise QuestionReviewError("请从原卷或答案册维护这道题。", status_code=409)
    review_approved = bool(data.get("review_approved"))
    changes = {
        key: data[key]
        for key in ("type", "subject", "module", "stem", "explanation")
        if key in data and data[key] is not None
    }
    qtype = changes.get("type", row.type)
    if qtype not in {"single", "multiple", "short"}:
        raise QuestionReviewError("题型不合法。", status_code=422)
    if data.get("difficulty") is not None:
        changes["difficulty"] = max(1, min(5, int(data["difficulty"])))
    if data.get("options") is not None:
        changes["options_json"] = json.dumps(data["options"], ensure_ascii=False)
    if "answer" in data and data["answer"] is not None:
        answer = answer_payload(qtype, data["answer"])
        if str(data["answer"]).strip() and not answer:
            raise QuestionReviewError("答案格式与题型不匹配。", status_code=422)
        previous = _loads(row.answer_json, {})
        same_choices = isinstance(previous, dict) and answer_payload(
            qtype, previous.get("value")
        ) == answer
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
    approving = review_approved and row.quality_status == "needs_review"
    if approving and row.paper_set_id:
        raise QuestionReviewError("套卷题请在套卷入口复核。", status_code=409)
    if not changes and not approving:
        return row, False
    if approving or changes.keys() & {"type", "stem", "options_json", "answer_json"}:
        if row.paper_set_id and "answer_json" in changes:
            raise QuestionReviewError("请在套卷答案册维护标准答案。", status_code=409)
        stem = changes.get("stem", row.stem)
        options = changes.get("options_json", row.options_json)
        ok, reason = check_question(
            qtype=qtype,
            stem=stem,
            options_json=options,
            answer_json=changes.get("answer_json", row.answer_json),
            rubric_json=row.rubric_json,
        )
        if not ok and (approving or reason != "答案缺失"):
            raise QuestionReviewError(reason, status_code=422)
        if not row.paper_set_id:
            needs_image = (
                row.source == "vision" or requires_question_image(stem, options)
            ) and (not question_has_visuals(row) or not row.crop_bbox_json)
            if approving and needs_image:
                raise QuestionReviewError(
                    "请先补齐并裁好题目所需的原图。", status_code=422
                )
            gap = context_gap(
                stem,
                options,
                material_text=row.context_id,
                has_visuals=question_has_visuals(row) and not needs_image,
            )
            previous_gap = row.context_review
            if not gap and (
                (previous_gap == "缺少作答所需的原图或表格" and question_has_visuals(row))
                or (previous_gap == "缺少题干列出的作答条件" and numbered_conditions(stem))
            ):
                previous_gap = ""
            if approving and (gap or previous_gap):
                raise QuestionReviewError(gap or previous_gap, status_code=422)
            active = (
                (approving or row.quality_status == "approved")
                and ok and not needs_image and not gap
            )
            changes["quality_status"] = "approved" if active else "needs_review"
            changes["context_review"] = gap or previous_gap
        changes["content_hash"] = text_fingerprint(stem, options)
    if await question_is_referenced(db, row.id):
        if row.paper_set_id:
            raise QuestionReviewError(
                "这道套卷题已被试卷引用，请到套卷入口重新复核。", status_code=409
            )
        try:
            row = await revise_question(db, row)
        except QuestionRevisionConflict as exc:
            raise QuestionReviewError(str(exc), status_code=409) from exc
    for key, value in changes.items():
        setattr(row, key, value)
    if row.paper_set_id and changes.keys() & {"stem", "options_json", "type"}:
        await invalidate_set_crop(db, row)
    if commit:
        await db.commit()
        await db.refresh(row)
    else:
        await db.flush()
    return row, True


async def ensure_question_page_image(db: AsyncSession, row: Question) -> Path | None:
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
    row.image_page_path = f"{material.id}/pages/p{row.source_page:04d}.png"
    await db.commit()
    return rendered[0].path


def _normalize_bbox(raw: object) -> list[float] | None:
    if not isinstance(raw, list) or len(raw) != 4:
        return None
    try:
        values = [float(item) for item in raw]
    except (TypeError, ValueError):
        return None
    if any(not math.isfinite(item) for item in values):
        return None
    # Some vision models return a 0-1000 (or 0-100) grid despite the prompt.
    if any(abs(item) > 1 for item in values):
        scale = 1000.0 if max(abs(item) for item in values) <= 1000 else 0.0
        if not scale:
            return None
        values = [item / scale for item in values]
    if any(item < 0 or item > 1 for item in values):
        return None
    x1, x2 = sorted((values[0], values[2]))
    y1, y2 = sorted((values[1], values[3]))
    if x2 - x1 < 0.02 or y2 - y1 < 0.02:
        return None
    return [x1, y1, x2, y2]


async def _locate_bbox_with_vision(
    db: AsyncSession, row: Question, page_path: Path
) -> list[float]:
    from app.services.settings_service import load_llm_settings
    from app.services.vision import VisionError, vision_configured, vision_json

    llm = await load_llm_settings(db)
    if not vision_configured(llm):
        raise QuestionReviewError(
            "请先在设置页配置多模态模型，再自动定位裁剪框。", status_code=422
        )
    options = _loads(row.options_json, [])
    option_text = "；".join(
        f"{item.get('key', '')}. {item.get('text', '')}"
        for item in options
        if isinstance(item, dict)
    )
    try:
        result = await vision_json(
            llm,
            system="你是考公题目定位助手，只输出 JSON。",
            prompt=(
                "下面是一页考公题本图片。请找到页面中符合下面描述的整道题，"
                "并给出覆盖题干、图形和 A/B/C/D 选项的归一化 bbox=[左,上,右,下]，坐标在 0 到 1 之间。"
                "找不到完整题目时 bbox 返回 null。只输出 JSON：{\"bbox\":[x1,y1,x2,y2]}。\n"
                f"题号：{row.question_no or '未知'}\n"
                f"题干：{row.stem[:500]}\n"
                f"选项：{option_text[:500]}"
            ),
            image_paths=[page_path],
            session_hint=f"question-crop:{row.id}",
            max_tokens=512,
        )
    except VisionError as exc:
        raise QuestionReviewError(f"多模态定位失败：{exc}", status_code=502) from exc
    bbox = _normalize_bbox(result.payload.get("bbox"))
    if bbox is None:
        raise QuestionReviewError("多模态模型未返回有效的裁剪框。", status_code=422)
    return bbox


async def crop_question_image(
    db: AsyncSession,
    question_id: str,
    bbox: list[float] | None = None,
    *,
    commit: bool = True,
) -> Question:
    row = await db.get(Question, question_id)
    if row is None:
        raise QuestionReviewError("题目不存在。", status_code=404)
    if row.quality_status in {"source_only", "archived"}:
        raise QuestionReviewError(
            "该题保留给原卷或已有试卷，不能覆盖题图。", status_code=409
        )
    if row.paper_set_id:
        raise QuestionReviewError(
            "套卷题请通过套卷复核工具重新解析裁图。", status_code=409
        )
    page = await ensure_question_page_image(db, row)
    if page is None:
        raise QuestionReviewError("这道题没有可裁剪的原页。", status_code=400)
    if bbox is None:
        bbox = await _locate_bbox_with_vision(db, row, page)
    else:
        bbox = _normalize_bbox(bbox)
        if bbox is None:
            raise QuestionReviewError(
                "裁剪框需要四个 0–1 之间的坐标，且区域不能太小。", status_code=400
            )
    if await question_is_referenced(db, row.id):
        try:
            row = await revise_question(db, row)
        except QuestionRevisionConflict as exc:
            raise QuestionReviewError(str(exc), status_code=409) from exc
    safe_id = Path(row.id).name
    target = UPLOAD_DIR / "questions" / f"{safe_id}.jpg"
    ok = await asyncio.to_thread(crop_question, page, target, bbox)
    if not ok:
        raise QuestionReviewError("裁剪失败，请调整裁剪框。", status_code=400)
    row.image_path = f"questions/{safe_id}.jpg"
    row.crop_bbox_json = json.dumps(bbox, ensure_ascii=False)
    if (
        row.context_review == "缺少作答所需的原图或表格"
        and question_has_visuals(row)
    ):
        row.context_review = ""
    if commit:
        await db.commit()
        await db.refresh(row)
    else:
        await db.flush()
    return row


async def repair_question_context(db: AsyncSession, question_id: str) -> Question:
    from app.services.deepseek_tools import resolve_config
    from app.services.question_context_repair import (
        ContextRepairError,
        repair_numbered_context,
    )
    from app.services.settings_service import load_llm_settings

    row = await db.get(Question, question_id)
    if row is None:
        raise QuestionReviewError("题目不存在。", status_code=404)
    try:
        llm = await load_llm_settings(db)
        row = await repair_numbered_context(db, row, resolve_config(llm))
    except ContextRepairError as exc:
        raise QuestionReviewError(str(exc), status_code=409) from exc
    except QuestionRevisionConflict as exc:
        raise QuestionReviewError(str(exc), status_code=409) from exc
    return row


async def save_question_context(
    db: AsyncSession,
    question_id: str,
    context_text: str,
    pages: list[int] | None = None,
) -> Question:
    row = await db.get(Question, question_id)
    if row is None:
        raise QuestionReviewError("题目不存在。", status_code=404)
    if row.quality_status in {"source_only", "archived"}:
        raise QuestionReviewError("请从原卷或答案册维护这道题。", status_code=409)
    if row.paper_set_id:
        raise QuestionReviewError("套卷题的材料请在套卷复核中处理。", status_code=409)
    text = (context_text or "").strip()
    if not text:
        raise QuestionReviewError("context_text 不能为空。", status_code=422)
    if len(text) > 16000:
        raise QuestionReviewError("context_text 过长，请只保留题干需要的材料。", status_code=422)
    page_values: tuple[int, ...] = ()
    if pages:
        cleaned = []
        for value in pages:
            try:
                number = int(value)
            except (TypeError, ValueError) as exc:
                raise QuestionReviewError(f"页码不合法：{value}", status_code=422) from exc
            if number <= 0:
                raise QuestionReviewError(f"页码不合法：{value}", status_code=422)
            if number not in cleaned:
                cleaned.append(number)
        page_values = tuple(sorted(cleaned))
    context_id = await store_context(
        db, row.material_id, SharedContext(text, page_values)
    )
    row.context_id = context_id
    gap = context_gap(
        row.stem,
        row.options_json,
        material_text=context_id,
        has_visuals=question_has_visuals(row),
    )
    row.context_review = gap
    if gap and row.quality_status == "approved":
        row.quality_status = "needs_review"
    await db.commit()
    await db.refresh(row)
    return row


async def inspect_question_image(db: AsyncSession, question_id: str) -> dict:
    from app.services.settings_service import load_llm_settings
    from app.services.vision import VisionError, vision_configured, vision_json

    row = await db.get(Question, question_id)
    if row is None:
        raise QuestionReviewError("题目不存在。", status_code=404)
    llm = await load_llm_settings(db)
    if not vision_configured(llm):
        raise QuestionReviewError(
            "请先在设置页配置多模态模型，再检查题目图片。", status_code=422
        )
    image_source = ""
    image_path: Path | None = None
    if row.image_path:
        root = UPLOAD_DIR.resolve()
        candidate = (root / row.image_path).resolve()
        if root in candidate.parents and candidate.is_file():
            image_path = candidate
            image_source = "question_image"
    if image_path is None:
        image_path = await ensure_question_page_image(db, row)
        image_source = "page_image"
    if image_path is None:
        raise QuestionReviewError("这道题没有可检查的题图或原页。", status_code=400)
    options = _loads(row.options_json, [])
    option_text = "；".join(
        f"{item.get('key', '')}. {item.get('text', '')}"
        for item in options
        if isinstance(item, dict)
    )
    try:
        result = await vision_json(
            llm,
            system="你是考公题目核对助手，只按图片可见内容输出 JSON，不补全或解题。",
            prompt=(
                "检查这张题目图片，核对它对应的题目信息。只输出 JSON："
                '{"printed_no":"图片中印刷的题号，没有则空字符串",'
                '"stem":"图片中的完整题干","options":{"A":"","B":"","C":"","D":""},'
                '"answer":"图片中明确标出的参考答案字母，没有则空字符串",'
                '"has_visual":false,"material":"图片中可见的图表/材料说明，没有则空字符串",'
                '"complete":true,"matches_stored":true,"issues":["发现的问题"]}。\n'
                f"题库记录的题号：{row.question_no or '无'}\n"
                f"题库记录的题干：{row.stem[:500]}\n"
                f"题库记录的选项：{option_text[:500]}"
            ),
            image_paths=[image_path],
            session_hint=f"question-inspect:{row.id}",
            max_tokens=1200,
        )
    except VisionError as exc:
        raise QuestionReviewError(f"图片检查失败：{exc}", status_code=502) from exc
    return {
        "question_id": row.id,
        "image_source": image_source,
        "observation": result.payload,
        "model": result.model,
    }


async def lookup_question_answer(db: AsyncSession, row: Question) -> dict:
    """Find an answer from the material's parsed answer booklet/map."""
    if row.paper_set_id:
        return {
            "question_id": row.id,
            "found": False,
            "reason": "套卷题答案请在答案册或套卷入口维护，使用 save_paper_set_answers 或 reverify_paper_set。",
        }
    material = await db.get(Material, row.material_id) if row.material_id else None
    if material is None:
        return {
            "question_id": row.id,
            "found": False,
            "reason": "题目没有关联资料，无法从答案表查找。",
        }
    answer_map = load_answer_map(material.answer_map_json)
    if not answer_map:
        return {
            "question_id": row.id,
            "found": False,
            "material_title": material.title,
            "reason": "这份资料没有已解析的答案表；可用答案册页面工具查找答案后手动保存。",
        }
    sets = list(
        (
            await db.scalars(
                select(PaperSet)
                .where(PaperSet.material_id == material.id)
                .order_by(PaperSet.order_index)
            )
        ).all()
    )
    set_title = ""
    if row.paper_set_id:
        paper_set = await db.get(PaperSet, row.paper_set_id)
        set_title = paper_set.title if paper_set else ""
    elif row.source_page > 0:
        containing = [
            paper for paper in sets
            if paper.start_page <= row.source_page <= paper.end_page
        ]
        if containing:
            containing.sort(key=lambda paper: paper.end_page - paper.start_page)
            set_title = containing[0].title
    if set_title:
        matched = match_answer_sections(answer_map, [set_title]).get(set_title, {})
    elif len(answer_map) == 1:
        set_title = next(iter(answer_map))
        matched = answer_map[set_title]
    else:
        return {
            "question_id": row.id,
            "found": False,
            "material_title": material.title,
            "reason": "无法确定这道题属于答案表的哪个章节。",
            "available_sections": list(answer_map)[:30],
        }
    if not matched:
        return {
            "question_id": row.id,
            "found": False,
            "material_title": material.title,
            "set_title": set_title,
            "reason": "答案表中没有找到匹配的套卷章节。",
            "available_sections": list(answer_map)[:30],
        }
    question_no = row.question_no
    if not question_no:
        prefix = re.match(r"^\s*(\d{1,3})\s*[.、．]", row.stem)
        if prefix:
            question_no = int(prefix.group(1))
    if not question_no:
        return {
            "question_id": row.id,
            "found": False,
            "material_title": material.title,
            "set_title": set_title,
            "reason": "题号为 0，无法自动匹配；请查看原页印刷题号后手动填写答案。",
        }
    answer = matched.get(question_no, "")
    if not answer:
        return {
            "question_id": row.id,
            "found": False,
            "material_title": material.title,
            "set_title": set_title,
            "question_no": question_no,
            "reason": "答案表中没有这个题号的答案。",
        }
    return {
        "question_id": row.id,
        "found": True,
        "answer": answer,
        "source": "answer_map",
        "material_title": material.title,
        "set_title": set_title,
        "question_no": question_no,
    }
