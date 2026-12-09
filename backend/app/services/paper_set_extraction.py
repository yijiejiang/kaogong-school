"""按套卷提取题目：把一套的页图交给多模态模型，解析材料/题目/答案。"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR, get_settings
from app.db.models import ExamQuestion, Job, Material, PaperSet, Question
from app.db.session import SessionLocal
from app.rag.page_images import render_pages
from app.schemas.settings import LlmSettings
from app.services.answer_key import load_set_answers
from app.services.paper_images import crop_question
from app.services.question_validation import check_question
from app.services.settings_service import load_llm_settings
from app.services.usage import record_usage
from app.services.vision import resolve_vision_endpoint, vision_json
from app.services.vision_questions import _normalize_bbox, _stem_fingerprint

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


def _to_pdf_page(value: int, paper_set: PaperSet, offset: int) -> int | None:
    if paper_set.start_page <= value <= paper_set.end_page:
        return value
    candidate = value + offset
    if paper_set.start_page <= candidate <= paper_set.end_page:
        return candidate
    relative = paper_set.start_page + value - 1
    if (
        1 <= value <= paper_set.end_page - paper_set.start_page + 1
        and paper_set.start_page <= relative <= paper_set.end_page
    ):
        return relative
    return None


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
    paper_set: PaperSet,
    offset: int,
) -> tuple[list[dict], list[dict]]:
    raw_materials = payload.get("materials")
    raw_questions = payload.get("questions")
    materials: list[dict] = []
    if isinstance(raw_materials, list):
        for index, item in enumerate(raw_materials):
            if not isinstance(item, dict):
                continue
            pages: list[int] = []
            raw_pages = item.get("pages") or item.get("page")
            if not isinstance(raw_pages, list):
                raw_pages = [raw_pages]
            for value in raw_pages:
                try:
                    page = _to_pdf_page(int(value), paper_set, offset)
                except (TypeError, ValueError):
                    page = None
                if page and page not in pages:
                    pages.append(page)
            materials.append(
                {
                    "index": index,
                    "pages": pages,
                    "bbox": _normalize_bbox(item.get("bbox")),
                    "text": str(item.get("text") or "")[:2000],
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
                    question.setdefault("material_index", index)
                    nested.append(question)
        raw_questions = nested

    questions: list[dict] = []
    seen: set[int] = set()
    for position, item in enumerate(raw_questions):
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("no") or item.get("number") or position + 1)
        except (TypeError, ValueError):
            continue
        if number <= 0 or number in seen:
            continue
        stem = str(item.get("stem") or "").strip()
        options = _normalize_options(item.get("options"))
        if not stem or not options:
            continue
        try:
            group = int(item.get("material_index") or 0)
        except (TypeError, ValueError):
            group = 0
        if materials:
            group = max(0, min(group, len(materials) - 1))
        else:
            group = 0
        try:
            question_page = _to_pdf_page(
                int(item.get("page") or 0), paper_set, offset
            )
        except (TypeError, ValueError):
            question_page = None
        seen.add(number)
        questions.append(
            {
                "no": number,
                "material_group": group,
                "page": question_page,
                "bbox": _normalize_bbox(item.get("bbox")),
                "stem": stem[:4000],
                "options": options,
            }
        )
    questions.sort(key=lambda item: item["no"])
    return materials, questions


def _material_pages(
    materials: list[dict],
    paper_set: PaperSet,
) -> list[list[int]]:
    result: list[list[int]] = []
    for index, material in enumerate(materials):
        pages = list(material.get("pages") or [])
        if not pages:
            page = paper_set.start_page + min(
                index, max(0, paper_set.end_page - paper_set.start_page)
            )
            pages = [page]
        result.append(pages)
    return result


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(UPLOAD_DIR.resolve()))


def _material_images(
    material: Material,
    paper_set: PaperSet,
    materials: list[dict],
    page_images: dict[int, Path],
) -> list[list[str]]:
    root = UPLOAD_DIR / material.id / "paper_sets" / paper_set.id
    root.mkdir(parents=True, exist_ok=True)
    page_lists = _material_pages(materials, paper_set)
    result: list[list[str]] = []
    for index, (material_info, pages) in enumerate(zip(materials, page_lists)):
        existing = [page for page in pages if page in page_images]
        if not existing:
            existing = [paper_set.start_page] if paper_set.start_page in page_images else []
        if not existing:
            fallback = next(iter(page_images), None)
            existing = [fallback] if fallback else []
        bbox = material_info.get("bbox")
        if bbox and len(existing) == 1:
            target = root / f"m{index}.jpg"
            if crop_question(page_images[existing[0]], target, bbox):
                result.append([_relative(target)])
                continue
        result.append([_relative(page_images[page]) for page in existing])
    return result


async def _extract_chunk(
    llm: LlmSettings,
    paper_set: PaperSet,
    material: Material,
    pages: list[int],
    page_images: dict[int, Path],
    expected: int,
) -> tuple[list[dict], list[dict], str, int, int]:
    images = [page_images[page] for page in pages if page in page_images]
    if not images:
        return [], [], "", 0, 0
    prompt = (
        f"这是一套「{paper_set.title}」的页面（PDF 第 {pages[0]}–{pages[-1]} 页，"
        f"页脚印刷页码 {pages[0] - material.page_offset}–{pages[-1] - material.page_offset}）。"
        "请识别这套里所有材料组和题目，按题目顺序输出 JSON：\n"
        '{"materials":[{"index":0,"pages":[54,55],"text":"材料简述（可选）",'
        '"bbox":[0.05,0.1,0.95,0.4]}],'
        '"questions":[{"no":1,"material_index":0,"page":54,'
        '"bbox":[0.1,0.35,0.9,0.55],"stem":"...",'
        '"options":[{"key":"A","text":"..."},{"key":"B","text":"..."},'
        '{"key":"C","text":"..."},{"key":"D","text":"..."}]}]}\n'
        "规则：每 5 题共用一段材料，按材料分组；pages 填该材料所在页的页脚印刷页码；"
        "bbox 填材料在单页上的归一化坐标（可省略）；"
        "每道题的 page 填题目所在页的页脚印刷页码，bbox 填题干和四个选项的区域"
        "（归一化 0–1，不要框材料表格）；"
        f"题号按页面顺序{'，识别 1–' + str(expected) + ' 题' if expected else '输出全部题'}；"
        "题干只录题目本身的文字，不要录材料；选项按原文录入；"
        "不要编造页面上没有的题；不要输出答案（答案另册）；只输出 JSON。"
    )
    result = await vision_json(
        llm,
        system="你是考公资料分析题本识别助手，只输出 JSON。",
        prompt=prompt,
        image_paths=images,
        session_hint=f"paper-set-extract:{paper_set.id}:{pages[0]}-{pages[-1]}",
        max_tokens=12000,
    )
    materials, questions = _parse_payload(
        result.payload, paper_set, material.page_offset
    )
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
        if "no" in data and "bbox" in data:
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
    material: Material,
    paper_set: PaperSet,
    pages: list[int],
    page_images: dict[int, Path],
    questions: list[dict],
) -> tuple[str, int, int]:
    """第一轮没给 bbox 时，用题目清单再要一次精确框。"""
    missing = [item for item in questions if not item.get("bbox")]
    if not missing:
        return "", 0, 0
    images = [page_images[page] for page in pages if page in page_images]
    if not images:
        return "", 0, 0
    lines = []
    for item in missing:
        page = item.get("page") or paper_set.start_page
        printed = page - material.page_offset
        lines.append(
            f"第 {item['no']} 题（第 {printed} 页）：{item['stem'][:60]}"
        )
    prompt = (
        "这是同一套卷的页面。请为下面列出的每道题给出题干和四个选项所在的"
        "归一化 bbox（0–1），只框题目本身，不要框材料表格；读不到就填 null。\n"
        + "\n".join(lines)
        + '\n只输出 JSON：{"items":[{"no":1,"page":54,'
        '"bbox":[0.1,0.3,0.9,0.6]}]}'
    )
    result = await vision_json(
        llm,
        system="你是考公题目区域定位助手，只输出 JSON。",
        prompt=prompt,
        image_paths=images,
        session_hint=f"paper-set-bbox:{paper_set.id}",
        max_tokens=4096,
    )
    raw_items = result.payload.get("items")
    if not isinstance(raw_items, list):
        raw_items = _raw_items(result.raw)
    by_number = {item["no"]: item for item in missing}
    if isinstance(raw_items, list):
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            try:
                number = int(raw.get("no"))
            except (TypeError, ValueError):
                continue
            item = by_number.get(number)
            if item is None:
                continue
            bbox = _normalize_bbox(raw.get("bbox"))
            if not bbox:
                continue
            try:
                page = _to_pdf_page(
                    int(raw.get("page") or 0),
                    paper_set,
                    material.page_offset,
                )
            except (TypeError, ValueError):
                page = None
            if page:
                item["page"] = page
            item["bbox"] = bbox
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
            llm, paper_set, material, pages, page_images, expected
        )
    )
    # 输出不完整时按页拆成两半再合并；再不行按两页一组拆
    if not questions or (expected and len(questions) < max(1, int(expected * 0.8))):
        merged_materials: dict[int, dict] = {}
        merged_questions: dict[int, dict] = {}
        for chunk in (pages[: len(pages) // 2], pages[len(pages) // 2 :]):
            if not chunk:
                continue
            chunk_materials, chunk_questions, chunk_model, pt, ct = (
                await _extract_chunk(
                    llm, paper_set, material, chunk, page_images, expected
                )
            )
            model = model or chunk_model
            prompt_tokens += pt
            completion_tokens += ct
            for item in chunk_materials:
                merged_materials.setdefault(len(merged_materials), item)
            for item in chunk_questions:
                merged_questions.setdefault(item["no"], item)
        materials = list(merged_materials.values())
        questions = sorted(merged_questions.values(), key=lambda item: item["no"])
    if progress:
        await progress(2, 5)

    if not questions:
        raise PaperSetExtractionError("模型没有识别出题目。")
    if not materials:
        materials = [
            {"index": 0, "pages": pages, "bbox": None, "text": ""}
        ]
    if any(not item.get("bbox") for item in questions):
        refined_model, extra_prompt, extra_completion = (
            await _refine_question_bboxes(
                llm, material, paper_set, pages, page_images, questions
            )
        )
        model = model or refined_model
        prompt_tokens += extra_prompt
        completion_tokens += extra_completion

    answers = load_set_answers(paper_set.answer_json)
    page_lists = _material_pages(materials, paper_set)
    images_by_group = _material_images(
        material, paper_set, materials, page_images
    )
    question_numbers = {item["no"] for item in questions}
    new_ids: set[str] = set()
    existing_rows = list(
        (
            await db.execute(
                select(Question).where(Question.paper_set_id == paper_set.id)
            )
        ).scalars()
    )
    existing_by_no = {row.question_no: row for row in existing_rows}
    set_root = UPLOAD_DIR / material.id / "paper_sets" / paper_set.id
    set_root.mkdir(parents=True, exist_ok=True)
    for item in questions:
        number = item["no"]
        question_id = f"q-set-{paper_set.id[3:]}-{number:02d}"
        row = existing_by_no.get(number) or await db.get(Question, question_id)
        if row is None:
            row = Question(id=question_id, paper_set_id=paper_set.id)
            db.add(row)
        answer = answers.get(number, "")
        qtype = "multiple" if len(answer) > 1 else "single"
        options_json = json.dumps(item["options"], ensure_ascii=False)
        answer_json = json.dumps({"value": answer}, ensure_ascii=False) if answer else "{}"
        ok, _ = check_question(
            qtype=qtype,
            stem=item["stem"],
            options_json=options_json,
            answer_json=answer_json,
        )
        group = item["material_group"]
        group_images = images_by_group[group] if group < len(images_by_group) else []
        question_page = item.get("page")
        if question_page not in page_images:
            question_page = (
                page_lists[group][0]
                if group < len(page_lists) and page_lists[group]
                else paper_set.start_page
            )
        question_bbox = item.get("bbox")
        question_image = ""
        if question_page in page_images and question_bbox:
            target = set_root / f"q{number:02d}.jpg"
            if crop_question(
                page_images[question_page], target, question_bbox
            ):
                question_image = _relative(target)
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
        row.image_page_path = (
            _relative(page_images[question_page])
            if question_page in page_images
            else (group_images[0] if group_images else "")
        )
        row.image_path = question_image
        row.crop_bbox_json = (
            json.dumps(question_bbox, ensure_ascii=False)
            if question_image
            else ""
        )
        row.content_hash = _stem_fingerprint(item["stem"])
        row.tags_json = json.dumps(["资料分析", paper_set.title], ensure_ascii=False)
        row.quality_status = "approved" if ok and answer else "needs_review"
        new_ids.add(row.id)

    # 清掉本次没再出现、且没有被试卷引用的旧题
    for row in existing_rows:
        if row.id in new_ids:
            continue
        referenced = (
            await db.execute(
                select(ExamQuestion.id)
                .where(ExamQuestion.question_id == row.id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if referenced is None:
            await db.delete(row)

    paper_set.question_count = len(question_numbers)
    paper_set.answer_count = len(answers)
    paper_set.expected_count = max(
        paper_set.expected_count, paper_set.answer_count, len(question_numbers)
    )
    paper_set.model = model
    paper_set.raw_json = json.dumps(
        {"materials": materials, "questions": questions}, ensure_ascii=False
    )
    paper_set.error = ""
    missing_answers = [
        number for number in question_numbers if number not in answers
    ]
    if not questions:
        paper_set.status = "failed"
    elif missing_answers or (
        paper_set.expected_count
        and len(question_numbers) < paper_set.expected_count
    ):
        paper_set.status = "partial"
    else:
        paper_set.status = "ready"
    await db.commit()
    if progress:
        await progress(3, 5)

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
    task = asyncio.create_task(run_paper_set_extraction_job(job.id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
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
        job.status = "processing"
        job.progress = 0.05
        job.message = "解析套卷"
        paper_set.status = "extracting"
        paper_set.error = ""
        await db.commit()

        async def progress(done: int, total: int) -> None:
            job.progress = 0.05 + 0.9 * (done / max(1, total))
            job.message = f"解析套卷 {done}/{total}"
            await db.commit()

        try:
            result = await extract_paper_set(
                db, set_id, progress=progress
            )
            job.status = "done"
            job.progress = 1.0
            job.message = f"已提取 {result['questions']} 题"
            job.result_json = json.dumps(result, ensure_ascii=False)
            await db.commit()
        except Exception as exc:
            logger.exception("paper set extraction failed")
            await db.rollback()
            paper_set = await db.get(PaperSet, set_id)
            job = await db.get(Job, job_id)
            if paper_set is not None:
                paper_set.status = "failed"
                paper_set.error = str(exc)[:1000]
            if job is not None:
                job.status = "failed"
                job.message = "套卷解析失败"
                job.error = str(exc)[:1000]
            await db.commit()
