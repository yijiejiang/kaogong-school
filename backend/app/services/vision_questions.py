"""从图片型 PDF 页面识别题目。

图形推理这类讲义/题本的题干在文字层里，选项和图形却通常是图片，
纯文本抽取拿不到完整选项和答案。这里把命中题目的页面渲染成图片，
交给多模态模型识别题干、选项、答案和题目区域，并把题目原图一起入库。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR, UPLOAD_DIR, get_settings
from app.db.models import Chunk, KnowledgePoint, Material, Question
from app.rag.page_images import is_sparse_page, render_pages
from app.schemas.settings import LlmSettings
from app.services.paper_images import crop_question
from app.services.question_context import SharedContext, context_gap, store_context
from app.services.question_identity import (
    question_is_referenced,
    requires_question_image,
    text_fingerprint,
)
from app.services.question_validation import check_question
from app.services.usage import record_usage
from app.services.vision import (
    resolve_vision_endpoint,
    vision_configured,
    vision_json,
)

logger = logging.getLogger(__name__)

MAX_VISION_PAGES = 120
VISION_BATCH_PAGES = 4
VISION_MAX_TOKENS = 8192
QUESTION_DIR = UPLOAD_DIR / "questions"

_QUESTION_PAGE_RE = re.compile(r"案例|例题|（20\d{2}|\(20\d{2}")
_QUESTION_PROMPT_RE = re.compile(r"从所给|下列|如图|填入|问号|符合|规律")
_LEADING_LABEL_RE = re.compile(
    r"^\s*(?:案例\s*[\d.．]+|第?\s*\d+\s*[.、．])\s*"
)
_CASE_ANSWER_RE = re.compile(r"案例\s*([0-9]+(?:\.[0-9]+)+)\s*([A-D])")
_QUESTION_START_RE = re.compile(
    r"^\s*(?:（20\d{2}[^）]*）|\(20\d{2}[^)]*\)|从所给|下列|把下面|"
    r"以下|根据以下|观察以下)",
    re.MULTILINE,
)

_SYSTEM_PROMPT = "你是严谨的考公题目识别助手，只输出 JSON。"

_PAGE_PROMPT = """你是考公题目识别助手。下面是一页讲义或题本的扫描图。
请识别本页中所有完整的单项选择题，只识别页面中明确出现的题，不得自己编写或改编题目。

只输出 JSON：
{"page_warnings":["..."],"questions":[{
  "number":"...","stem":"...",
  "options":[{"key":"A","text":"..."},{"key":"B","text":"..."},
             {"key":"C","text":"..."},{"key":"D","text":"..."}],
  "answer":"A/B/C/D 或空字符串",
  "explanation":"...",
  "bbox":[x1,y1,x2,y2],
  "confidence":0.0,"context_complete":true,"material_text":"","material_pages":[]
}]}

规则：
1. 题干按页面原文录入；看不清的字用“□”代替，不要猜。
2. 选项文字看不清或只有图形时，text 填“见图”，仍保留 A/B/C/D 四项。
3. 答案只在页面明确标出（圈选、答案、解析）时填写；没有就留空，
   不要自己解题或猜答案。
4. bbox 必须覆盖整道题：题干、图形以及题目下方的 A/B/C/D 四个选项，
   不能只框题干或图形；归一化坐标 0–1，拿不准就填 null，不要瞎给。
5. 不要识别目录、纯知识点讲解、没有选项的正文。
6. 一页有多道题就全部返回；没有完整题就返回空数组。
7. number 优先填页面上的「案例 X.Y.Z」编号；没有就填页内题号。
8. 只识别标记为目标页且在该页开始的题。相邻页仅用于补读题目或共用材料。
9. 保留全部编号条件。将明确属于该题的共用材料原文放进 material_text，其页码按图片标签填入
   material_pages。跨页续文或图表也要填入其页码。只有确认题干、条件、图表及选项齐全才把
   context_complete 设为 true。缺页或材料归属不清时设为 false；不要补造文字。
10. 不要输出 Markdown 代码块或任何解释性文字。"""


def _clip(value: object, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _normalize_options(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    options: list[dict] = []
    for index, item in enumerate(raw[:4]):
        if isinstance(item, dict):
            key = _clip(item.get("key"), 1).upper() or "ABCD"[index]
            text = _clip(item.get("text") or item.get("content"), 200)
        else:
            key = "ABCD"[index]
            text = _clip(item, 200)
        options.append({"key": key, "text": text or "见图"})
    if len(options) != 4:
        return []
    if {item["key"] for item in options} != set("ABCD"):
        options = [
            {"key": "ABCD"[index], "text": item["text"]}
            for index, item in enumerate(options)
        ]
    return options


def _normalize_bbox(raw: object) -> list[float] | None:
    if not isinstance(raw, list) or len(raw) != 4:
        return None
    try:
        values = [float(value) for value in raw]
    except (TypeError, ValueError):
        return None
    if any(value < 0 or value > 1 for value in values):
        return None
    x1, y1, x2, y2 = values
    x1, x2 = sorted((x1, x2))
    y1, y2 = sorted((y1, y2))
    if x2 - x1 < 0.02 or y2 - y1 < 0.02:
        return None
    return [x1, y1, x2, y2]


def _expand_bboxes(
    items: list[dict],
    *,
    bottom_pad: float = 0.08,
    last_extra: float = 0.08,
    last_floor: float = 0.9,
) -> None:
    """模型框常漏掉下方选项：按题目顺序补下边界，同时避免把下一题标题带进来。"""
    items.sort(
        key=lambda item: (item["bbox"][1] if item.get("bbox") else 1.0)
    )
    tops = [
        item["bbox"][1] if item.get("bbox") else None for item in items
    ]
    for position, item in enumerate(items):
        bbox = item.get("bbox")
        if not bbox:
            continue
        top = max(0.0, bbox[1] - 0.01)
        next_top = next(
            (
                tops[index]
                for index in range(position + 1, len(tops))
                if tops[index] is not None
            ),
            None,
        )
        if next_top is not None:
            # 离下一题还远，多半是漏了选项；已经贴近下一题就只留很小的余量
            gap = next_top - bbox[3]
            pad = bottom_pad if gap > 0.02 else min(bottom_pad, 0.02)
            bottom = max(bbox[3], min(next_top - 0.004, bbox[3] + pad))
        else:
            bottom = max(bbox[3] + last_extra, last_floor)
        item["bbox"] = [0.01, top, 0.99, min(0.99, bottom)]


def _vision_question_id(
    material_id: str, page: int, fingerprint: str, position: int, bbox: list[float] | None
) -> str:
    anchor = round(bbox[1] * 200) if bbox else ""
    digest = hashlib.sha1(
        f"vision|{material_id}|{page}|{fingerprint}|{position}|{anchor}".encode()
    ).hexdigest()[:16]
    return f"q-vision-{digest}"


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(UPLOAD_DIR.resolve()))


def _nearby_crop(raw: str, bbox: list[float]) -> bool:
    try:
        old = _normalize_bbox(json.loads(raw))
    except (TypeError, ValueError):
        return False
    if old is None:
        return False
    overlap = min(old[3], bbox[3]) - max(old[1], bbox[1])
    return abs(old[1] - bbox[1]) < 0.035 and overlap >= 0.65 * max(old[3] - old[1], bbox[3] - bbox[1])


def _candidate_pages(chunks: list[Chunk]) -> list[int]:
    by_page: dict[int, list[str]] = {}
    for chunk in chunks:
        if not chunk.page:
            continue
        by_page.setdefault(chunk.page, []).append(chunk.content or "")
    pages: list[int] = []
    for page, texts in by_page.items():
        text = "\n".join(texts)
        if not _QUESTION_PAGE_RE.search(text):
            continue
        if not all(letter in text for letter in "ABCD"):
            continue
        # 目录页会罗列大量「百大图形」，但没有真正的题干
        if (
            text.count("百大图形") >= 8
            and not _QUESTION_PROMPT_RE.search(text)
        ):
            continue
        if (
            len(_CASE_ANSWER_RE.findall(text)) >= 3
            and not _QUESTION_PROMPT_RE.search(text)
        ):
            continue
        pages.append(page)
    return sorted(pages)


def visual_review_pages(
    chunks: list[Chunk], *, complete_pages: set[int], incomplete_pages: set[int], page_count: int
) -> list[int]:
    texts: dict[int, list[str]] = {}
    visual = set()
    for chunk in chunks:
        if not chunk.page:
            continue
        texts.setdefault(chunk.page, []).append(chunk.content or "")
        if chunk.figure_paths_json not in (None, "", "[]") or re.search(
            r"如图|下图|下表|如表|图形中|见图|图表|图\s*[\d一二三]", chunk.content or ""
        ):
            visual.add(chunk.page)
    sparse = {
        page for page, parts in texts.items() if is_sparse_page("\n".join(parts))
    } | (set(range(1, page_count + 1)) - texts.keys())
    candidates = visual | incomplete_pages | (set(_candidate_pages(chunks)) - complete_pages)
    return [*sorted(candidates), *sorted(sparse - candidates)]


def _clean_stem(text: str) -> str:
    match = _QUESTION_START_RE.search(text)
    if match and match.start() > 0:
        return text[match.start() :].strip()
    return text.strip()


def _normalize_question(
    raw: dict,
    *,
    material: Material,
    page: int,
    kp_id: str,
    kp_name: str,
    tags: list[str],
    answer_map: dict[str, str],
    available_pages: set[int] | None = None,
) -> dict | None:
    raw_stem = _clip(raw.get("stem"), 2000)
    stem = _clean_stem(_LEADING_LABEL_RE.sub("", raw_stem))
    stem = re.sub(r"\n\s*见图\s*$", "", stem)
    stem = re.sub(r"\n\s*[A-D](?:\s+[A-D])*\s*$", "", stem).strip()
    options = _normalize_options(raw.get("options"))
    if not stem or len(stem) < 6 or not options:
        return None
    number = _clip(raw.get("number"), 40)
    case_match = re.search(r"案例\s*([0-9]+(?:\.[0-9]+)+)", raw_stem)
    case_number = case_match.group(1) if case_match else ""
    if not case_number:
        match = re.search(r"([0-9]+(?:\.[0-9]+)+)", number)
        case_number = match.group(1) if match else ""
    answer = _clip(raw.get("answer"), 1).upper()
    if answer not in {"A", "B", "C", "D"}:
        answer = ""
    known_answer = answer_map.get(case_number, "")
    conflict = bool(known_answer and answer and known_answer != answer)
    if known_answer:
        answer = known_answer
    explanation = _clip(raw.get("explanation"), 1200)
    confidence = raw.get("confidence")
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = 0.7
    options_json = json.dumps(options, ensure_ascii=False)
    answer_json = json.dumps(
        {"value": answer} if answer else {}, ensure_ascii=False
    )
    ok, _ = check_question(
        qtype="single",
        stem=stem,
        options_json=options_json,
        answer_json=answer_json,
    )
    bbox = _normalize_bbox(raw.get("bbox"))
    material_text = _clip(raw.get("material_text"), 16000)
    material_pages = raw.get("material_pages") or []
    context_pages = {
        value for value in material_pages
        if type(value) is int and available_pages and value in available_pages
    } if isinstance(material_pages, list) else set()
    valid_pages = isinstance(material_pages, list) and all(
        type(value) is int and value in (available_pages or ()) for value in material_pages
    )
    complete = raw.get("context_complete") is True and valid_pages
    unsupported_context = available_pages is not None and (
        not valid_pages or bool(material_text and not context_pages)
    )
    if not (complete and context_pages):
        material_text = ""
    gap = context_gap(
        stem, options_json, material_text=material_text,
        has_visuals=bool(bbox and (complete or available_pages is None)),
    )
    if unsupported_context or raw.get("context_complete") is False or (
        available_pages is not None and requires_question_image(stem, options_json) and not complete
    ):
        gap = gap or "待核对图表、续页或共用材料"
    quality = "approved" if ok and bbox and confidence >= 0.6 and not conflict and not gap else "needs_review"
    source_line = f"来源：{material.title} 第 {page} 页"
    explanation = (
        f"{explanation}\n\n{source_line}".strip() if explanation else source_line
    )
    return {
        "stem": stem,
        "options_json": options_json,
        "answer_json": answer_json,
        "explanation": explanation,
        "difficulty": 3,
        "source": "vision",
        "tags_json": json.dumps(tags, ensure_ascii=False),
        "knowledge_point_id": kp_id,
        "knowledge_point_name": kp_name,
        "quality_status": quality,
        "bbox": bbox,
        "confidence": confidence,
        "context_review": gap,
        "context": SharedContext(material_text, tuple(sorted(context_pages))) if material_text else None,
        "source_pages": sorted({page} | context_pages) if complete else [page],
        "question_no": int(number) if number.isdecimal() and int(number) <= 999 else 0,
    }


async def _extract_page(
    llm: LlmSettings,
    image: Path,
    page: int,
    material: Material,
    kp_id: str,
    kp_name: str,
    tags: list[str],
    answer_map: dict[str, str],
    neighbor_images: dict[int, Path] | None = None,
) -> tuple[list[dict], str, int, int]:
    inputs = {page: image, **(neighbor_images or {})}
    ordered = sorted(inputs.items())
    result = await vision_json(
        llm,
        system=_SYSTEM_PROMPT,
        prompt=_PAGE_PROMPT,
        image_paths=[path for _, path in ordered],
        image_labels=[
            f"原 PDF 第 {number} 页（{'目标页' if number == page else '相邻页'}）"
            for number, _ in ordered
        ],
        session_hint=f"vision-questions:{material.id}",
        max_tokens=VISION_MAX_TOKENS,
    )
    payload = result.payload
    items: list[dict] = []
    warnings: list[str] = []
    raw_warnings = payload.get("page_warnings")
    if isinstance(raw_warnings, list):
        warnings.extend(_clip(item, 120) for item in raw_warnings if item)
    raw_questions = payload.get("questions")
    if isinstance(raw_questions, list):
        for raw in raw_questions:
            if not isinstance(raw, dict):
                continue
            item = _normalize_question(
                raw,
                material=material,
                page=page,
                kp_id=kp_id,
                kp_name=kp_name,
                tags=tags,
                answer_map=answer_map,
                available_pages=set(inputs),
            )
            if item is not None:
                item["page"] = page
                item["page_image"] = image
                items.append(item)
    # 有题时不把「答案未标出/选项是图」这类提示当成失败；答案表会补答案
    warning_text = "" if items else ", ".join(warnings)
    return items, warning_text, result.prompt_tokens, result.completion_tokens


async def extract_vision_questions(
    db: AsyncSession,
    material: Material,
    llm: LlmSettings,
    *,
    progress: Callable[[int, int], Awaitable[None]] | None = None,
    max_pages: int = MAX_VISION_PAGES,
    candidate_pages: list[int] | None = None,
    context_pages: set[int] | None = None,
) -> dict:
    """识别这份 PDF 里的图片题并入库，返回统计和提示。"""
    if get_settings().mock_llm:
        return {"questions": 0, "warning": "演示模式不会调用多模态识别。"}
    if not (material.filename or "").lower().endswith(".pdf"):
        return {"questions": 0, "warning": ""}
    if not vision_configured(llm):
        return {
            "questions": 0,
            "warning": (
                "这份 PDF 以图片题为主，文字层没有完整题目。"
                "请到设置页配置多模态模型后，重新点「从资料重新识别」。"
            ),
        }

    source = (DATA_DIR / material.file_path).resolve()
    if DATA_DIR.resolve() not in source.parents or not source.is_file():
        return {"questions": 0, "warning": "原始 PDF 不存在，无法识别图片题。"}

    chunks = list(
        (
            await db.execute(
                select(Chunk).where(Chunk.material_id == material.id)
            )
        ).scalars()
    )
    answer_map: dict[str, str] = {}
    for chunk in chunks:
        for number, letter in _CASE_ANSWER_RE.findall(chunk.content or ""):
            answer_map[number] = letter
    if candidate_pages is None:
        candidate_pages = _candidate_pages(chunks)
    if not candidate_pages:
        return {"questions": 0, "warning": "没有找到疑似图片题的页面。"}
    truncated = len(candidate_pages) > max_pages
    pages = candidate_pages[:max_pages]

    points = {
        point.id: point
        for point in (await db.execute(select(KnowledgePoint))).scalars()
    }
    by_page: dict[int, list[Chunk]] = {}
    for chunk in chunks:
        if chunk.page:
            by_page.setdefault(chunk.page, []).append(chunk)

    default_point = next(
        (
            point
            for point in points.values()
            if point.module == material.module and point.name == "图形推理"
        ),
        None,
    )
    if default_point is None:
        default_point = next(
            (
                point
                for point in points.values()
                if point.module == material.module and point.level >= 2
            ),
            None,
        )

    needs_neighbors = set(pages) & (context_pages or set())
    adjacent = {
        value for page in needs_neighbors for value in (page - 1, page + 1)
        if 1 <= value <= material.pdf_page_count
    }
    page_images = await asyncio.to_thread(
        render_pages,
        source,
        sorted(set(pages) | adjacent),
        UPLOAD_DIR / material.id / "pages",
    )
    image_by_page = {image.page: image.path for image in page_images}

    existing: dict[tuple[int, str], list[Question]] = {}
    text_questions: dict[tuple[int, str], list[Question]] = {}
    for row in await db.scalars(select(Question).where(
        Question.source.in_(["vision", "material"]), Question.material_id == material.id,
        Question.source_page.in_(pages),
    )):
        index = existing if row.source == "vision" else text_questions
        index.setdefault((row.source_page, text_fingerprint(row.stem, row.options_json)), []).append(row)
    warnings: list[str] = []
    created = 0
    needs_review = 0
    prompt_tokens = 0
    completion_tokens = 0
    model = ""

    for start in range(0, len(pages), VISION_BATCH_PAGES):
        batch = [
            page for page in pages[start : start + VISION_BATCH_PAGES]
            if page in image_by_page
        ]
        tasks = []
        for page in batch:
            page_kp_id = ""
            page_kp_name = ""
            counts: dict[str, int] = {}
            for chunk in by_page.get(page, []):
                if chunk.knowledge_point_id:
                    counts[chunk.knowledge_point_id] = (
                        counts.get(chunk.knowledge_point_id, 0) + 1
                    )
            force_graphics = (
                "图形推理" in (material.title or "")
                or "图推" in (material.title or "")
            )
            if force_graphics and default_point is not None:
                page_kp_id = default_point.id
                page_kp_name = default_point.name
            elif counts:
                page_kp_id = max(counts, key=counts.get)
                page_kp_name = (
                    points[page_kp_id].name
                    if page_kp_id in points
                    else ""
                )
            if not page_kp_id and default_point is not None:
                page_kp_id = default_point.id
                page_kp_name = default_point.name
            page_text = "\n".join(
                chunk.content for chunk in by_page.get(page, [])
            )
            tag_values: list[str] = []
            if page_kp_name:
                tag_values.append(page_kp_name)
            if (
                "图形" in (material.title or "")
                or "图形" in page_kp_name
                or "图形推理" in page_text
            ):
                tag_values.append("图形推理")
            tags = list(dict.fromkeys(tag_values))[:5]
            tasks.append(
                _extract_page(
                    llm,
                    image_by_page[page],
                    page,
                    material,
                    page_kp_id,
                    page_kp_name,
                    tags,
                    answer_map,
                    neighbor_images={
                        number: image_by_page[number] for number in (page - 1, page + 1)
                        if page in needs_neighbors and number in image_by_page
                    },
                )
            )
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for page, result in zip(batch, results):
            if isinstance(result, Exception):
                logger.warning(
                    "vision question page %s failed: %s", page, result
                )
                warnings.append(f"第 {page} 页识别失败")
                continue
            items, page_warning, pt, ct = result
            prompt_tokens += pt
            completion_tokens += ct
            if page_warning:
                warnings.append(f"第 {page} 页：{page_warning}")
            _expand_bboxes(items)

            used: set[str] = set()
            for position, item in enumerate(items):
                fingerprint = text_fingerprint(item["stem"], item["options_json"])
                matching_text = text_questions.get((page, fingerprint), [])
                if any(row.quality_status == "approved" for row in matching_text):
                    continue
                qid = _vision_question_id(material.id, page, fingerprint, position, item["bbox"])
                row = await db.get(Question, qid)
                if row is None and item["bbox"]:
                    row = next((
                        old for old in existing.get((page, fingerprint), [])
                        if old.id not in used and _nearby_crop(old.crop_bbox_json, item["bbox"])
                    ), None)
                if row is not None:
                    used.add(row.id)
                if row is not None and (
                    row.quality_status != "needs_review" or item["quality_status"] != "approved"
                    or await question_is_referenced(db, row.id)
                ):
                    continue
                target = QUESTION_DIR / f"{qid}.jpg"
                cropped = await asyncio.to_thread(
                    crop_question, item["page_image"], target, item["bbox"]
                )
                if not cropped:
                    item["quality_status"] = "needs_review"
                    cropped = await asyncio.to_thread(
                        crop_question, item["page_image"], target, None
                    )
                if not cropped:
                    warnings.append(f"第 {page} 页有一道题图片裁剪失败")
                    continue
                candidate = Question(
                        id=qid,
                        type="single",
                        subject=material.subject,
                        module=material.module,
                        knowledge_point_id=item["knowledge_point_id"],
                        knowledge_point_name=item["knowledge_point_name"],
                        stem=item["stem"],
                        options_json=item["options_json"],
                        answer_json=item["answer_json"],
                        explanation=item["explanation"],
                        difficulty=item["difficulty"],
                        source=item["source"],
                        material_id=material.id,
                        content_hash=fingerprint,
                        image_path=_relative(target),
                        source_page=page,
                        question_no=item["question_no"],
                        context_review=item["context_review"],
                        context_id=await store_context(db, material.id, item["context"]) if item["context"] else "",
                        source_pages_json=json.dumps(item["source_pages"]),
                        material_images_json=json.dumps([
                            _relative(image_by_page[number]) for number in item["source_pages"]
                            if number != page and number in image_by_page
                        ]),
                        image_page_path=_relative(item["page_image"]),
                        crop_bbox_json=(
                            json.dumps(item["bbox"], ensure_ascii=False)
                            if item["bbox"]
                            else ""
                        ),
                        tags_json=item["tags_json"],
                        quality_status=item["quality_status"],
                )
                if row is None:
                    db.add(candidate)
                    existing.setdefault((page, fingerprint), []).append(candidate)
                    used.add(candidate.id)
                    created += 1
                else:
                    for key in ("answer_json", "explanation", "quality_status", "image_path",
                                "image_page_path", "crop_bbox_json", "context_review", "context_id",
                                "source_pages_json", "material_images_json", "question_no"):
                        setattr(row, key, getattr(candidate, key))
                if item["quality_status"] != "approved":
                    needs_review += 1
                else:
                    for text_row in matching_text:
                        if text_row.quality_status == "needs_review":
                            text_row.quality_status = "archived"
                if created and created % 20 == 0:
                    await db.commit()
        if progress is not None:
            try:
                await progress(min(start + len(batch), len(pages)), len(pages))
            except Exception:
                logger.debug("vision question progress failed", exc_info=True)

    await db.commit()
    if prompt_tokens or completion_tokens:
        try:
            endpoint = resolve_vision_endpoint(llm)
            model = endpoint.model
            await record_usage(
                db,
                user_id=get_settings().default_user_id,
                session_id="",
                role="vision",
                model=endpoint.model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                llm=llm,
                api_base=endpoint.api_base,
            )
        except Exception:
            logger.warning("failed to record vision question usage", exc_info=True)
    if truncated:
        warnings.append(
            f"题目页较多，本次只识别了前 {max_pages} 页，可再次运行继续识别。"
        )
    if created == 0 and not warnings:
        warnings.append("页面里没有识别出题干、选项和答案完整的题。")
    return {
        "questions": created,
        "needs_review": needs_review,
        "pages": len(pages),
        "model": model,
        "warning": "；".join(dict.fromkeys(warnings))[:600],
    }
