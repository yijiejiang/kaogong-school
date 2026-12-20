"""按套卷提取题目：把一套的页图交给多模态模型，解析材料/题目/答案。"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR, get_settings
from app.db.models import Job, Material, PaperSet, Question
from app.db.session import SessionLocal
from app.rag.page_images import render_pages
from app.schemas.settings import LlmSettings
from app.services.answer_key import load_set_answers
from app.services.job_recovery import (
    begin_job_attempt,
    job_should_retry,
    mark_job_failed,
    mark_job_retrying,
    schedule_job,
)
from app.services.paper_images import crop_question_pages
from app.services.paper_set_verification import (
    VERIFICATION_VERSION,
    has_visual_material,
    verified_question_ids,
    verify_paper_crops,
)
from app.services.question_assets import PAPER_ORIGINAL_SOURCE
from app.services.question_identity import question_is_referenced, revise_question, text_fingerprint
from app.services.question_validation import answer_payload, check_question
from app.services.settings_service import load_llm_settings
from app.services.usage import record_usage
from app.services.vision import VisionError, resolve_vision_endpoint, vision_json
from app.services.vision_questions import _normalize_bbox

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int], Awaitable[None]]
_tasks: set[asyncio.Task] = set()


class PaperSetExtractionError(RuntimeError):
    pass


def _pdf_path(material: Material) -> Path:
    path = (DATA_DIR / material.file_path).resolve()
    if DATA_DIR.resolve() not in path.parents or not path.is_file():
        raise PaperSetExtractionError("原始 PDF 不存在。")
    return path


REGION_INSTRUCTIONS = (
    "regions 中的 pdf_page 必须照抄本次提供的 PDF 页号，不能使用页脚印刷页码。"
    "bbox 为该页内归一化坐标 [左,上,右,下]。"
    "跨页内容按阅读顺序逐页返回，每页一个框。没有看到完整范围就返回空数组。"
    "框要包含本题内容并排除前后题、页眉和页脚。"
)


def _parse_regions(raw: object, pages: set[int]) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        return []
    regions: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            return []
        page = item.get("pdf_page")
        bbox = _normalize_bbox(item.get("bbox"))
        if type(page) is not int or page not in pages or not bbox:
            return []
        if not all(math.isfinite(value) for value in bbox):
            return []
        if regions and page != regions[-1]["pdf_page"] + 1:
            return []
        regions.append({"pdf_page": page, "bbox": bbox})
    return regions


def _normalize_options(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    options: list[dict] = []
    for index, item in enumerate(raw[:4]):
        if isinstance(item, dict):
            key = str(item.get("key") or "ABCD"[index]).strip()[:1].upper()
            text = str(item.get("text") or item.get("content") or "").strip()[:500]
        else:
            key = "ABCD"[index]
            text = str(item or "").strip()[:500]
        options.append({"key": key, "text": text or "见图"})
    if len(options) != 4 or {item["key"] for item in options} != set("ABCD"):
        return []
    return options


def _parse_payload(
    payload: dict,
    pages: set[int],
) -> tuple[list[dict], list[dict]]:
    raw_materials = payload.get("materials")
    raw_questions = payload.get("questions")
    materials: list[dict] = []
    groups: dict[int, int] = {}
    if isinstance(raw_materials, list):
        for index, item in enumerate(raw_materials):
            if not isinstance(item, dict):
                continue
            group = item.get("index", index)
            if type(group) is not int or group in groups:
                continue
            groups[group] = len(materials)
            materials.append(
                {
                    "regions": _parse_regions(item.get("regions"), pages),
                    "visual_material": item.get("visual_material") is True,
                }
            )

    # 兼容嵌套格式：materials[].questions[]
    if not isinstance(raw_questions, list):
        raw_questions = []
    if not raw_questions and materials:
        nested: list[dict] = []
        for index, item in enumerate(payload.get("materials") or []):
            if not isinstance(item, dict):
                continue
            for question in item.get("questions") or []:
                if isinstance(question, dict):
                    question = dict(question)
                    question.setdefault("material_index", item.get("index", index))
                    nested.append(question)
        raw_questions = nested

    questions: list[dict] = []
    seen: set[int] = set()
    for item in raw_questions:
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("no") or item.get("number"))
        except (TypeError, ValueError):
            continue
        if number <= 0 or number in seen:
            continue
        stem = str(item.get("stem") or "").strip()
        options = _normalize_options(item.get("options"))
        if not stem or not options:
            continue
        group = item.get("material_index")
        material_group = groups.get(group, -1) if type(group) is int else -1
        seen.add(number)
        questions.append(
            {
                "no": number,
                "material_group": material_group,
                "needs_material": group is not None,
                "visual_material": item.get("visual_material") is True,
                "regions": _parse_regions(item.get("regions"), pages),
                "stem": stem[:4000],
                "options": options,
            }
        )
    questions.sort(key=lambda item: item["no"])
    return materials, questions


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(UPLOAD_DIR.resolve()))


def _crop_regions(
    regions: list[dict], page_images: dict[int, Path], target: Path
) -> Path | None:
    inputs = [(page_images[part["pdf_page"]], part["bbox"]) for part in regions]
    return target if crop_question_pages(inputs, target) else None


def _widen_visual_regions(regions: list[dict]) -> list[dict]:
    """扩大已横跨正文的框，只改左右边界，避免吞入上下题或相邻栏。"""
    widened = []
    for part in regions:
        left, top, right, bottom = part["bbox"]
        if right - left >= 0.60:
            left, right = min(left, 0.045), max(right, 0.955)
        widened.append({**part, "bbox": [left, top, right, bottom]})
    return widened


def _crop_candidates(
    questions: list[dict],
    materials: list[dict],
    page_images: dict[int, Path],
    folder: Path,
) -> list[dict]:
    group_images: dict[int, Path | None] = {}
    visual_groups = {
        question["material_group"] for question in questions if has_visual_material(question)
    }
    candidates = []
    for question in questions:
        number = question["no"]
        group = question["material_group"]
        visual = has_visual_material(question) or (
            0 <= group < len(materials) and materials[group].get("visual_material") is True
        )
        if visual:
            question["visual_material"] = True
            question["regions"] = _widen_visual_regions(question["regions"])
        if "relocated_material" in question:
            regions = question["relocated_material"]
            material_image = _crop_regions(
                _widen_visual_regions(regions) if visual else regions,
                page_images, folder / f"m-q{number:02d}.jpg",
            )
        elif 0 <= group < len(materials):
            if group not in group_images:
                regions = materials[group]["regions"]
                group_images[group] = _crop_regions(
                    _widen_visual_regions(regions) if visual or group in visual_groups else regions,
                    page_images, folder / f"m{group}.jpg",
                )
            material_image = group_images[group]
        else:
            material_image = None
        candidates.append({
            "question": question,
            "image": _crop_regions(question["regions"], page_images, folder / f"q{number:02d}.jpg"),
            "material": material_image,
        })
    return candidates


async def _extract_chunk(
    llm: LlmSettings,
    paper_set: PaperSet,
    pages: list[int],
    page_images: dict[int, Path],
    expected: int,
) -> tuple[list[dict], list[dict], str, int, int]:
    input_pages = [page for page in pages if page in page_images]
    if not input_pages:
        return [], [], "", 0, 0
    prompt = (
        f"识别「{paper_set.title}」的材料组和题目，按原印刷题号输出 JSON。"
        "只有需要共用材料或题前资料时才分配 material_index，否则返回 null。"
        "材料的框只包含材料；题目的框包含题号、题干和选项，遇到图形选项须完整框住。"
        "独立题如果自带数据或图表，应完整框住，不能只框最后一行问题。"
        "题目或材料含图表时标记 visual_material=true。"
        "框左右边界以题号、图表、最长题干和最右选项的并集为准，不能只按图表宽度定框。"
        "保留实际题号，不要按图片顺序重新编号，也不要给答案。"
        f"{'全套有 ' + str(expected) + ' 题，本次只输出所给图片里出现的题目。' if expected else ''}"
        + REGION_INSTRUCTIONS
        + '\n{"materials":[{"index":0,"visual_material":true,"regions":[{"pdf_page":17,"bbox":[0.1,0.1,0.9,0.4]}]}],'
        '"questions":[{"no":10,"material_index":0,"visual_material":true,"regions":'
        '[{"pdf_page":17,"bbox":[0.1,0.4,0.9,0.9]},'
        '{"pdf_page":18,"bbox":[0.1,0.1,0.9,0.2]}],'
        '"stem":"...","options":[{"key":"A","text":"..."}]}]}\n'
        "示例页号仅用于说明格式。请输出四个选项，图形选项文字写“见图”。"
    )
    result = await vision_json(
        llm,
        system="你是考公资料分析题本识别助手，只输出 JSON。",
        prompt=prompt,
        image_paths=[page_images[page] for page in input_pages],
        image_labels=[f"PDF 页号 pdf_page={page}" for page in input_pages],
        session_hint=f"paper-set-extract:{paper_set.id}:{pages[0]}-{pages[-1]}",
        max_tokens=12000,
    )
    materials, questions = _parse_payload(result.payload, set(input_pages))
    return (
        materials,
        questions,
        result.model,
        result.prompt_tokens,
        result.completion_tokens,
    )


def _raw_items(raw: str) -> list[dict]:
    """模型有时直接返回数组而不是 {"items": [...]}，从原文里兜底取数组。"""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    try:
        data = json.loads(text, strict=False)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        if isinstance(data.get("items"), list):
            return [item for item in data["items"] if isinstance(item, dict)]
        if "no" in data and "regions" in data:
            return [data]
    start = text.find("[")
    if start < 0:
        return []
    depth = 0
    in_string = False
    escaped = False
    for position in range(start, len(text)):
        current = text[position]
        if in_string:
            if escaped:
                escaped = False
            elif current == "\\":
                escaped = True
            elif current == '"':
                in_string = False
            continue
        if current == '"':
            in_string = True
        elif current == "[":
            depth += 1
        elif current == "]":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(
                        text[start : position + 1], strict=False
                    )
                except json.JSONDecodeError:
                    return []
                return [
                    item for item in parsed if isinstance(item, dict)
                ] if isinstance(parsed, list) else []
    return []


async def _refine_question_bboxes(
    llm: LlmSettings,
    paper_set: PaperSet,
    pages: list[int],
    page_images: dict[int, Path],
    questions: list[dict],
) -> tuple[str, int, int]:
    missing = questions
    input_pages = [page for page in pages if page in page_images]
    if not missing or not input_pages:
        return "", 0, 0
    lines = [
        f"第 {item['no']} 题：{item['stem'][:180]}；选项："
        + "；".join(f"{option['key']}. {option['text'][:120]}" for option in item["options"])
        for item in missing
    ]
    prompt = (
        "对照原题号和题干定位以下题目。只有两者都匹配时才给裁切区域。"
        "用选项区分提问句相似的题。保留完整题干、四个选项和独立题自带的数据或图表。"
        "尤其检查题干行尾、横排最右选项、图表标题和坐标轴。含图表时标记 visual_material=true。"
        "需要另附材料时返回 material_regions，否则返回空数组。"
        + REGION_INSTRUCTIONS
        + "\n" + "\n".join(lines)
        + '\n只输出 JSON：{"items":[{"no":10,"visual_material":true,"regions":[{"pdf_page":17,"bbox":[0.1,0.3,0.9,0.6]}],"material_regions":[]}]}'
    )
    result = await vision_json(
        llm,
        system="你是考公题目区域定位助手，只输出 JSON。",
        prompt=prompt,
        image_paths=[page_images[page] for page in input_pages],
        image_labels=[f"PDF 页号 pdf_page={page}" for page in input_pages],
        session_hint=f"paper-set-bbox:{paper_set.id}",
        max_tokens=4096,
    )
    raw_items = result.payload.get("items")
    if not isinstance(raw_items, list):
        raw_items = _raw_items(result.raw)
    by_number = {item["no"]: item for item in missing}
    allowed_pages = set(input_pages)
    for raw in raw_items:
        if not isinstance(raw, dict) or type(raw.get("no")) is not int:
            continue
        item = by_number.get(raw["no"])
        if item is None:
            continue
        regions = _parse_regions(raw.get("regions"), allowed_pages)
        if regions:
            item["regions"] = regions
            if raw.get("visual_material") is True:
                item["visual_material"] = True
            material_regions = _parse_regions(raw.get("material_regions"), allowed_pages)
            if material_regions:
                item["relocated_material"] = material_regions
                item["needs_material"] = True
    return result.model, result.prompt_tokens, result.completion_tokens


async def extract_paper_set(
    db: AsyncSession,
    set_id: str,
    llm: LlmSettings | None = None,
    progress: ProgressCallback | None = None,
) -> dict:
    paper_set = await db.get(PaperSet, set_id)
    if paper_set is None:
        raise PaperSetExtractionError("套卷不存在。")
    material = await db.get(Material, paper_set.material_id)
    if material is None:
        raise PaperSetExtractionError("套卷所属资料不存在。")
    llm = llm or await load_llm_settings(db)
    expected = paper_set.expected_count or paper_set.answer_count
    pages = list(range(paper_set.start_page, paper_set.end_page + 1))
    if not pages:
        raise PaperSetExtractionError("套卷页范围为空。")
    rendered = await asyncio.to_thread(
        render_pages,
        _pdf_path(material),
        pages,
        UPLOAD_DIR / material.id / "paper_sets" / paper_set.id / "pages",
    )
    page_images = {item.page: item.path for item in rendered}
    if not page_images:
        raise PaperSetExtractionError("套卷页面渲染失败。")
    if progress:
        await progress(1, 5)

    materials, questions, model, prompt_tokens, completion_tokens = (
        await _extract_chunk(
            llm, paper_set, pages, page_images, expected
        )
    )
    # 拆页时保留边界两侧的页，避免正好把一道跨页题截断。
    if len(pages) >= 4 and (not questions or (expected and len(questions) < expected)):
        merged_materials = list(materials)
        merged_questions = {item["no"]: item for item in questions}
        middle = len(pages) // 2
        for chunk in (pages[:middle + 1], pages[middle - 1:]):
            chunk_materials, chunk_questions, chunk_model, pt, ct = (
                await _extract_chunk(
                    llm, paper_set, chunk, page_images, expected
                )
            )
            model = model or chunk_model
            prompt_tokens += pt
            completion_tokens += ct
            group_offset = len(merged_materials)
            merged_materials.extend(chunk_materials)
            for item in chunk_questions:
                group = item["material_group"]
                question = {
                    **item,
                    "material_group": group_offset + group if group >= 0 else -1,
                }
                previous = merged_questions.get(item["no"])
                if previous is None or len(question["regions"]) > len(previous["regions"]):
                    merged_questions[item["no"]] = question
        materials = merged_materials
        questions = sorted(merged_questions.values(), key=lambda item: item["no"])
    if progress:
        await progress(2, 5)

    if not questions:
        raise PaperSetExtractionError("模型没有识别出题目。")
    # 裁图写到本次解析专属目录，旧题在数据库提交前仍引用原有文件。
    if progress:
        await progress(3, 5)
    set_root = UPLOAD_DIR / material.id / "paper_sets" / paper_set.id / uuid.uuid4().hex
    candidates = _crop_candidates(questions, materials, page_images, set_root)
    errors, pt, ct = await verify_paper_crops(
        llm, candidates, f"paper-set-verify:{paper_set.id}"
    )
    prompt_tokens += pt
    completion_tokens += ct

    retry = [
        dict(candidate["question"])
        for candidate in candidates
        if errors[candidate["question"]["no"]]
        and errors[candidate["question"]["no"]] != "裁图复核服务未返回结果"
    ]
    recovered: dict[int, dict] = {}
    for start in range(0, len(retry), 6):
        batch = retry[start : start + 6]
        for item in batch:
            item["regions"] = []
        try:
            _, pt, ct = await _refine_question_bboxes(
                llm, paper_set, pages, page_images, batch
            )
        except VisionError:
            logger.warning("paper set crop relocation failed", exc_info=True)
            continue
        prompt_tokens += pt
        completion_tokens += ct
        recropped = _crop_candidates(
            [item for item in batch if item["regions"]], materials, page_images, set_root / "retry"
        )
        retry_errors, pt, ct = await verify_paper_crops(
            llm, recropped, f"paper-set-recheck:{paper_set.id}:{start}"
        )
        prompt_tokens += pt
        completion_tokens += ct
        for candidate in recropped:
            number = candidate["question"]["no"]
            if not retry_errors[number]:
                recovered[number] = candidate
                errors[number] = ""
            else:
                errors[number] = retry_errors[number]

    answers = load_set_answers(paper_set.answer_json)
    question_numbers = {item["no"] for item in questions}
    verified_ids: list[str] = []
    old_verified = verified_question_ids(paper_set.raw_json) or set()
    if not question_numbers and old_verified:
        raise PaperSetExtractionError("这次未识别到题目，已保留上一版复核结果。")
    existing_rows = list(
        (
            await db.execute(
                select(Question).where(
                    Question.paper_set_id == paper_set.id,
                    Question.source != PAPER_ORIGINAL_SOURCE,
                    Question.quality_status != "archived",
                )
            )
        ).scalars()
    )
    existing_by_no = {row.question_no: row for row in existing_rows}
    for candidate in candidates:
        number = candidate["question"]["no"]
        candidate = recovered.get(number, candidate)
        item = candidate["question"]
        question_id = f"q-set-{paper_set.id[3:]}-{number:02d}"
        row = existing_by_no.get(number)
        answer = answers.get(number, "")
        qtype = "multiple" if len(answer) > 1 else "single"
        options_json = json.dumps(item["options"], ensure_ascii=False)
        answer_json = json.dumps(answer_payload(qtype, answer), ensure_ascii=False)
        ok, _ = check_question(
            qtype=qtype,
            stem=item["stem"],
            options_json=options_json,
            answer_json=answer_json,
        )
        verified = not errors[number]
        group = item["material_group"]
        group_images = [_relative(candidate["material"])] if verified and candidate["material"] else []
        regions = item["regions"]
        question_page = regions[0]["pdf_page"] if verified else 0
        question_image = _relative(candidate["image"]) if verified else ""
        if row and row.id in old_verified and row.quality_status == "approved" and (not verified or not ok):
            continue
        if row and await question_is_referenced(db, row.id):
            row = await revise_question(db, row)
        elif row is None:
            if await db.get(Question, question_id):
                question_id = f"q-revision-{uuid.uuid4().hex}"
            row = Question(id=question_id, paper_set_id=paper_set.id)
            db.add(row)
        if verified:
            verified_ids.append(row.id)
        else:
            old_verified.discard(row.id)
        row.type = qtype
        row.subject = "行测"
        row.module = "资料分析"
        row.stem = item["stem"]
        row.options_json = options_json
        row.answer_json = answer_json
        row.explanation = f"来源：{material.title} · {paper_set.title} 第 {number} 题"
        row.difficulty = 3
        row.source = "paper_set"
        row.material_id = material.id
        row.paper_set_id = paper_set.id
        row.question_no = number
        row.material_group = group
        row.material_images_json = json.dumps(group_images, ensure_ascii=False)
        row.source_page = question_page
        context_regions = item.get("relocated_material") or (
            materials[group]["regions"] if 0 <= group < len(materials) else []
        )
        row.source_pages_json = json.dumps(sorted({
            region["pdf_page"] for region in [*regions, *context_regions]
        }))
        row.context_review = "" if verified else errors[number]
        row.image_page_path = (
            _relative(page_images[question_page])
            if question_page in page_images
            else ""
        )
        row.image_path = question_image
        row.crop_bbox_json = (
            json.dumps(regions[0]["bbox"], ensure_ascii=False)
            if question_image
            else ""
        )
        row.content_hash = text_fingerprint(item["stem"], options_json)
        row.tags_json = json.dumps(["资料分析", paper_set.title], ensure_ascii=False)
        row.quality_status = "approved" if ok and verified else "needs_review"

    paper_set.question_count = len(question_numbers)
    paper_set.answer_count = len(answers)
    paper_set.expected_count = max(
        paper_set.expected_count, paper_set.answer_count, len(question_numbers)
    )
    paper_set.model = model
    paper_set.raw_json = json.dumps(
        {
            "verification_version": VERIFICATION_VERSION,
            "verified_question_ids": sorted(old_verified | set(verified_ids)),
            "verification_errors": {no: reason for no, reason in errors.items() if reason},
            "materials": materials,
            "questions": [
                recovered[item["no"]]["question"] if item["no"] in recovered else item
                for item in questions
            ],
        },
        ensure_ascii=False,
    )
    paper_set.error = ""
    missing_answers = [
        number for number in question_numbers if number not in answers
    ]
    failure_counts = Counter(reason for reason in errors.values() if reason)
    if failure_counts:
        details = "；".join(
            f"{reason} {count} 题" for reason, count in failure_counts.most_common(4)
        )
        paper_set.error = f"裁图复核通过 {len(verified_ids)}/{len(questions)} 题。{details}。"
    if not questions:
        paper_set.status = "failed"
    elif missing_answers or any(errors.values()) or (
        paper_set.expected_count
        and len(question_numbers) < paper_set.expected_count
    ):
        paper_set.status = "partial"
    else:
        paper_set.status = "ready"
    await db.commit()
    if progress:
        await progress(4, 5)

    if prompt_tokens or completion_tokens:
        try:
            endpoint = resolve_vision_endpoint(llm)
            await record_usage(
                db,
                user_id=get_settings().default_user_id,
                session_id="",
                role="vision",
                model=endpoint.model or model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                llm=llm,
                api_base=endpoint.api_base,
            )
        except Exception:
            logger.warning("failed to record paper set usage", exc_info=True)
    if progress:
        await progress(5, 5)
    return {
        "questions": len(question_numbers),
        "answers": len(answers),
        "status": paper_set.status,
        "missing_answers": missing_answers[:20],
        "verified_questions": len(verified_ids),
        "unverified_questions": sum(bool(reason) for reason in errors.values()),
        "model": model,
    }


async def start_paper_set_extraction(db: AsyncSession, set_id: str) -> Job:
    paper_set = await db.get(PaperSet, set_id)
    if paper_set is None:
        raise PaperSetExtractionError("套卷不存在。")
    if paper_set.status == "extracting":
        raise PaperSetExtractionError("这套卷正在解析，请稍候。")
    job = Job(
        id=uuid.uuid4().hex,
        type="paper_set_extract",
        status="pending",
        message="排队中",
        payload_json=json.dumps({"set_id": set_id}, ensure_ascii=False),
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    schedule_job(job.id, run_paper_set_extraction_job(job.id))
    return job


async def run_paper_set_extraction_job(job_id: str) -> None:
    async with SessionLocal() as db:
        job = await db.get(Job, job_id)
        if job is None:
            return
        try:
            payload = json.loads(job.payload_json or "{}")
        except json.JSONDecodeError:
            payload = {}
        set_id = str(payload.get("set_id") or "")
        paper_set = await db.get(PaperSet, set_id)
        if paper_set is None:
            job.status = "failed"
            job.error = "套卷不存在。"
            await db.commit()
            return
        begin_job_attempt(job)
        job.progress = 0.05
        job.message = "解析套卷"
        previous_status = paper_set.status
        paper_set.status = "extracting"
        paper_set.error = ""
        await db.commit()

        async def progress(done: int, total: int) -> None:
            job.progress = 0.05 + 0.9 * (done / max(1, total))
            job.message = "正在复核裁图，必要时自动重裁" if done == 3 else f"解析套卷 {done}/{total}"
            await db.commit()

        try:
            result = await extract_paper_set(
                db, set_id, progress=progress
            )
            job.status = "done"
            job.progress = 1.0
            job.message = (
                f"已识别 {result['questions']} 题，裁图复核通过 {result['verified_questions']} 题"
            )
            job.result_json = json.dumps(result, ensure_ascii=False)
            await db.commit()
        except Exception as exc:
            logger.exception("paper set extraction failed")
            await db.rollback()
            paper_set = await db.get(PaperSet, set_id)
            job = await db.get(Job, job_id)
            retry = job is not None and job_should_retry(job, exc)
            if job is not None:
                if retry:
                    mark_job_retrying(
                        job, exc, "套卷解析中断，稍后自动重试"
                    )
                else:
                    mark_job_failed(job, exc, "套卷解析失败")
            if paper_set is not None:
                if retry:
                    paper_set.status = "extracting"
                    paper_set.error = "解析中断，系统会自动重试。"
                else:
                    paper_set.status = (
                        previous_status
                        if previous_status in {"ready", "partial"}
                        else "failed"
                    )
                    paper_set.error = str(exc)[:1000]
            await db.commit()
