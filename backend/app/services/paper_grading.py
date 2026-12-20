"""纸卷批改：照片预处理、视觉识别、复核数据与提交入库。"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import uuid
from datetime import UTC, timedelta
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import UPLOAD_DIR
from app.db.models import (
    Answer,
    Attempt,
    Exam,
    ExamQuestion,
    KnowledgePoint,
    Notification,
    PaperGrading,
    PaperPage,
    PaperQuestion,
    Question,
    utcnow,
)
from app.db.session import SessionLocal
from app.exams.grading import grade_attempt
from app.rag.tagging import load_prepared_points, tag_text_multi
from app.schemas.settings import LlmSettings
from app.services.paper_images import (
    PaperImageError,
    crop_question,
    prepare_image,
    split_bands,
    validate_upload,
)
from app.services.question_extraction import _normalize_tags, _stem_fingerprint
from app.services.question_identity import requires_question_image, text_fingerprint
from app.services.question_validation import answer_choices, answer_payload, check_question
from app.services.settings_service import load_llm_settings
from app.services.usage import record_usage
from app.services.vision import (
    VisionError,
    VisionNotConfigured,
    VisionPayloadTooLarge,
    resolve_vision_endpoint,
    vision_configured,
    vision_json,
)

logger = logging.getLogger(__name__)

MAX_PAGES = 30
DEFAULT_SCORE = {"single": 3.0, "multiple": 3.0, "short": 8.0}
# 单轮任务内页级自动重试：最多 3 次尝试，间隔 2s、6s。
PAGE_RETRY_DELAYS: tuple[float, ...] = (2.0, 6.0)
PAGE_ATTEMPTS_PER_RUN = len(PAGE_RETRY_DELAYS) + 1
# 仍未恢复的临时错误，由后台巡检按退避间隔自动再试（共 4 轮，约 8 分钟窗口）。
AUTO_RETRY_DELAYS: tuple[float, ...] = (15.0, 45.0, 120.0, 300.0)
MAX_PAGE_ATTEMPTS = (len(AUTO_RETRY_DELAYS) + 1) * PAGE_ATTEMPTS_PER_RUN
PAPER_RECOVERY_INTERVAL = 15.0

SYSTEM_PROMPT = (
    "你是严谨的公务员考试阅卷老师。你只输出 JSON，"
    "不要 Markdown，不要输出解释性文字。"
)

PAGE_PROMPT = """请识别并批改这张纸质试卷照片里的所有题目。

科目：{subject}
模块：{module}
这是第 {page_no}/{page_count} 页。

要求：
1. 逐题识别题号、题干、选项；图形题在 has_figure 标 true。
2. 客观题：只认学生最终标记（打勾、圈选、划掉后重写的字母），student_answer.value 填字母；
   没有作答就留空。correct_answer.value 填正确答案；照片里没有答案键时你自己解题。
3. 主观题：type 填 short，student_answer.text 转录学生手写内容（看不清就留空并写 warning），
   按评分点给分，rubric 每项包含 point、keywords、score，comment 写一句评语。
4. 不要把印刷的答案/解析当成学生作答。
5. bbox 是这道题在整张图片中的位置，归一化到 0–1，格式 [x1,y1,x2,y2]；
   无法确定就留空数组。has_figure 表示题目是否含图形。
6. 不确定的地方写进 warnings，不要猜。

只返回这个 JSON：
{{"page_warnings":["..."],"questions":[{{
  "number":"1","type":"single|multiple|short","stem":"...",
  "options":[{{"key":"A","text":"..."}}],
  "student_answer":{{"value":"","text":"","confidence":0.0}},
  "correct_answer":{{"value":"","reference":""}},
  "rubric":[{{"point":"...","keywords":[],"score":2}}],
  "score":0,"max_score":3,"confidence":0.0,
  "warnings":[],"bbox":[0.0,0.0,1.0,1.0],"has_figure":false,
  "comment":"","tags":[]
}}]}}"""

BAND_PROMPT = """这是同一页试卷的第 {band_no}/{band_count} 条竖向切片，
只识别切片里完整出现的题目，不要重复切片边缘被截断的题。
其余要求同上一轮：按题目返回 JSON，bbox 相对这张切片归一化。"""


class PaperError(RuntimeError):
    """纸卷批改的业务错误，消息可以直接给用户看。"""


_paper_tasks: dict[str, asyncio.Task] = {}


def _schedule_paper_task(paper_id: str, coro) -> bool:
    existing = _paper_tasks.get(paper_id)
    if existing is not None and not existing.done():
        coro.close()
        return False
    task = asyncio.create_task(coro)

    def _cleanup(done: asyncio.Task) -> None:
        if _paper_tasks.get(paper_id) is done:
            _paper_tasks.pop(paper_id, None)
        if not done.cancelled():
            exc = done.exception()
            if exc is not None:
                logger.error(
                    "paper task crashed: %s", paper_id, exc_info=exc
                )

    _paper_tasks[paper_id] = task
    task.add_done_callback(_cleanup)
    return True


def _error_text(exc: BaseException) -> str:
    text = str(exc).strip()
    return (text or exc.__class__.__name__)[:300]


def _is_retryable_error(exc: Exception) -> bool:
    if isinstance(exc, (VisionNotConfigured, VisionPayloadTooLarge, PaperError)):
        return False
    if isinstance(exc, VisionError):
        return bool(getattr(exc, "retryable", False))
    if isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError, OSError)):
        return True
    if isinstance(exc, OperationalError):
        text = str(exc).lower()
        return "locked" in text or "busy" in text
    return False


def _auto_retry_delay(attempts: int) -> float | None:
    if not AUTO_RETRY_DELAYS:
        return None
    index = max(0, (attempts - 1) // PAGE_ATTEMPTS_PER_RUN)
    if index >= len(AUTO_RETRY_DELAYS):
        return None
    return AUTO_RETRY_DELAYS[index]


def page_auto_retry_pending(page: PaperPage) -> bool:
    attempts = page.attempts or 0
    return (
        page.status == "failed"
        and page.error_kind == "transient"
        and attempts < MAX_PAGE_ATTEMPTS
        and _auto_retry_delay(attempts) is not None
    )


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(UPLOAD_DIR.resolve()))


def _resolve(relative: str) -> Path:
    root = UPLOAD_DIR.resolve()
    path = (root / relative).resolve()
    if root not in path.parents:
        raise PaperError("图片路径不合法。")
    return path


def _loads(value: str, default):
    try:
        data = json.loads(value or "")
    except json.JSONDecodeError:
        return default
    return data if isinstance(data, type(default)) else default


def _to_float(value: object, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _normalize_options(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    options: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if isinstance(item, str):
            key, text = chr(ord("A") + index), item
        elif isinstance(item, dict):
            key = str(item.get("key") or chr(ord("A") + index)).strip().upper()[:1]
            text = str(item.get("text") or "").strip()
        else:
            continue
        if not key or not text or key in seen:
            continue
        seen.add(key)
        options.append({"key": key, "text": text[:1000]})
        if len(options) >= 6:
            break
    return options


def _normalize_answer(raw: object) -> dict:
    reference = ""
    if isinstance(raw, dict):
        value = str(raw.get("value") or "").strip()
        text = str(raw.get("text") or "").strip()
        reference = str(raw.get("reference") or "").strip()
        confidence = _clamp(_to_float(raw.get("confidence"), 0.0))
    elif isinstance(raw, str):
        value = raw.strip()
        text = raw.strip()
        confidence = 0.0
    else:
        value = text = ""
        confidence = 0.0
    return {
        "value": value,
        "text": text,
        "reference": reference,
        "confidence": confidence,
    }


def _normalize_rubric(
    raw: object, max_score: float
) -> list[dict]:
    points: list[dict] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                point = item.strip()
                if point:
                    points.append(
                        {"point": point, "keywords": [], "score": 0.0}
                    )
            elif isinstance(item, dict):
                point = str(item.get("point") or item.get("title") or "").strip()
                if not point:
                    continue
                keywords = [
                    str(value).strip()
                    for value in item.get("keywords") or []
                    if str(value).strip()
                ][:6]
                points.append(
                    {
                        "point": point[:200],
                        "keywords": keywords,
                        "score": round(
                            max(0.0, _to_float(item.get("score"), 0.0)), 1
                        ),
                    }
                )
    if not points and max_score > 0:
        points = [
            {
                "point": "要点完整、结合题目材料",
                "keywords": [],
                "score": round(max_score, 1),
            }
        ]
    return points[:8]


def _normalize_bbox(raw: object) -> list[float]:
    if not isinstance(raw, list) or len(raw) != 4:
        return []
    try:
        x1, y1, x2, y2 = (_clamp(float(value)) for value in raw)
    except (TypeError, ValueError):
        return []
    x1, x2 = sorted((x1, x2))
    y1, y2 = sorted((y1, y2))
    if (x2 - x1) * (y2 - y1) < 0.005:
        return []
    return [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)]


def _normalize_question(
    raw: object, paper: PaperGrading, page: PaperPage
) -> dict | None:
    if not isinstance(raw, dict):
        return None
    stem = str(raw.get("stem") or raw.get("question") or "").strip()
    if not stem:
        return None
    qtype = str(raw.get("type") or "single").strip().lower()
    if qtype in {"essay", "subjective", "short_answer"}:
        qtype = "short"
    if qtype not in {"single", "multiple", "short"}:
        qtype = "single"
    options = _normalize_options(raw.get("options"))
    if qtype != "short" and len(options) < 2:
        qtype = "short"
    default_score = DEFAULT_SCORE[qtype]
    max_score = max(0.5, min(50.0, _to_float(raw.get("max_score"), default_score)))
    score = max(0.0, min(max_score, _to_float(raw.get("score"), 0.0)))
    warnings = [
        str(item).strip()[:120]
        for item in raw.get("warnings") or []
        if str(item).strip()
    ][:5]
    tags = _normalize_tags(
        [
            str(item).strip()
            for item in raw.get("tags") or []
            if str(item).strip()
        ]
    )
    return {
        "number": str(raw.get("number") or "").strip()[:32],
        "type": qtype,
        "stem": stem[:4000],
        "options_json": json.dumps(options, ensure_ascii=False),
        "student_answer_json": json.dumps(
            _normalize_answer(raw.get("student_answer")), ensure_ascii=False
        ),
        "correct_answer_json": json.dumps(
            _normalize_answer(raw.get("correct_answer")), ensure_ascii=False
        ),
        "rubric_json": json.dumps(
            _normalize_rubric(raw.get("rubric"), max_score), ensure_ascii=False
        ),
        "score": round(score, 1),
        "max_score": round(max_score, 1),
        "confidence": round(_clamp(_to_float(raw.get("confidence"), 0.0)), 2),
        "warnings_json": json.dumps(warnings, ensure_ascii=False),
        "bbox_json": json.dumps(_normalize_bbox(raw.get("bbox"))),
        "has_figure": bool(raw.get("has_figure")),
        "comment": str(raw.get("comment") or raw.get("explanation") or "").strip()[:1000],
        "tags_json": json.dumps(tags, ensure_ascii=False),
        "module": paper.module,
    }


def _dedupe_key(item: dict) -> str:
    return f"{item['number']}|{_stem_fingerprint(item['stem'])}"


def _merge_questions(items: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for item in items:
        key = _dedupe_key(item)
        previous = merged.get(key)
        if previous is None:
            merged[key] = item
            continue
        prev_bbox = _loads(previous.get("bbox_json", "[]"), [])
        item_bbox = _loads(item.get("bbox_json", "[]"), [])
        prev_area = (
            (prev_bbox[2] - prev_bbox[0]) * (prev_bbox[3] - prev_bbox[1])
            if len(prev_bbox) == 4
            else 0.0
        )
        item_area = (
            (item_bbox[2] - item_bbox[0]) * (item_bbox[3] - item_bbox[1])
            if len(item_bbox) == 4
            else 0.0
        )
        if item_area > prev_area or item.get("confidence", 0) > previous.get(
            "confidence", 0
        ):
            merged[key] = item
    return list(merged.values())


async def ensure_unique_paper_title(
    db: AsyncSession, user_id: str, title: str, exclude_id: str = ""
) -> None:
    clean = title.strip()
    if not clean:
        return
    query = select(PaperGrading.id).where(
        PaperGrading.user_id == user_id,
        func.lower(func.trim(PaperGrading.title)) == clean.lower(),
    )
    if exclude_id:
        query = query.where(PaperGrading.id != exclude_id)
    if await db.scalar(query.limit(1)) is not None:
        raise PaperError(f"已有同名试卷《{clean}》，请更换名称。")


async def create_paper(
    db: AsyncSession,
    *,
    user_id: str,
    title: str,
    subject: str,
    module: str,
    duration_minutes: int,
    client_token: str = "",
) -> PaperGrading:
    token = client_token.strip()[:64]
    if token:
        existing = await db.scalar(
            select(PaperGrading)
            .where(
                PaperGrading.user_id == user_id,
                PaperGrading.client_token == token,
            )
            .limit(1)
        )
        if existing is not None:
            return existing
    clean_title = title.strip()[:255] or "纸卷批改"
    await ensure_unique_paper_title(db, user_id, clean_title)
    paper = PaperGrading(
        id=uuid.uuid4().hex,
        user_id=user_id,
        client_token=token,
        title=clean_title,
        subject=subject.strip()[:32] or "行测",
        module=module.strip()[:64],
        duration_minutes=max(0, min(300, int(duration_minutes or 0))),
        status="draft",
    )
    db.add(paper)
    await db.commit()
    await db.refresh(paper)
    return paper


async def delete_paper(db: AsyncSession, paper: PaperGrading) -> None:
    if paper.status in {"processing", "committing"}:
        raise PaperError("纸卷正在识别或入库中，暂时不能删除。")
    await db.execute(
        delete(PaperQuestion).where(PaperQuestion.paper_id == paper.id)
    )
    await db.execute(delete(PaperPage).where(PaperPage.paper_id == paper.id))
    await db.delete(paper)
    await db.commit()
    shutil.rmtree(UPLOAD_DIR / "paper" / paper.id, ignore_errors=True)


async def add_page(
    db: AsyncSession,
    paper: PaperGrading,
    upload,
    order_index: int,
) -> PaperPage:
    if paper.status in {"processing", "committing", "committed"}:
        raise PaperError("这份纸卷正在处理或已经提交，不能继续加页。")
    pages = list(
        (
            await db.execute(
                select(PaperPage).where(PaperPage.paper_id == paper.id)
            )
        ).scalars()
    )
    data = await upload.read()
    filename = upload.filename or "page.jpg"
    try:
        validate_upload(filename, len(data))
    except PaperImageError as exc:
        raise PaperError(str(exc)) from exc

    suffix = Path(filename).suffix.lower()
    index = max(1, int(order_index or len(pages) + 1))
    existing = next(
        (item for item in pages if item.order_index == index), None
    )
    if existing is None and len(pages) >= MAX_PAGES:
        raise PaperError(f"一份纸卷最多 {MAX_PAGES} 页。")
    base = UPLOAD_DIR / "paper" / paper.id
    original = base / "original" / f"p{index:02d}{suffix}"
    processed = base / "processed" / f"p{index:02d}.jpg"
    original.parent.mkdir(parents=True, exist_ok=True)
    original.write_bytes(data)
    try:
        width, height = await asyncio.to_thread(
            prepare_image, original, processed
        )
    except PaperImageError as exc:
        raise PaperError(str(exc)) from exc

    if existing is not None:
        # 断网重传同一页时按页码覆盖，避免生成重复页。
        await db.execute(
            delete(PaperQuestion).where(PaperQuestion.page_id == existing.id)
        )
        page = existing
        page.original_path = _relative(original)
        page.processed_path = _relative(processed)
        page.width = width
        page.height = height
        page.status = "pending"
        page.error = ""
        page.error_kind = ""
        page.attempts = 0
        page.raw_json = "{}"
    else:
        page = PaperPage(
            id=uuid.uuid4().hex,
            paper_id=paper.id,
            order_index=index,
            original_path=_relative(original),
            processed_path=_relative(processed),
            width=width,
            height=height,
            status="pending",
        )
        db.add(page)
    await db.commit()
    await db.refresh(page)
    return page


async def delete_page(db: AsyncSession, paper: PaperGrading, page_id: str) -> None:
    page = await db.get(PaperPage, page_id)
    if page is None or page.paper_id != paper.id:
        raise PaperError("这一页不存在。")
    if paper.status in {"processing", "committing", "committed"}:
        raise PaperError("这份纸卷正在处理或已经提交，不能删页。")
    for relative in (page.original_path, page.processed_path):
        if not relative:
            continue
        try:
            _resolve(relative).unlink(missing_ok=True)
        except PaperError:
            pass
    await db.execute(
        delete(PaperQuestion).where(PaperQuestion.page_id == page.id)
    )
    await db.delete(page)
    await db.commit()


async def start_processing(db: AsyncSession, paper: PaperGrading) -> None:
    if _paper_active(paper.id) or paper.status == "processing":
        return
    pages = list(
        (
            await db.execute(
                select(PaperPage)
                .where(PaperPage.paper_id == paper.id)
                .order_by(PaperPage.order_index)
            )
        ).scalars()
    )
    if not pages:
        raise PaperError("先上传试卷照片。")
    if len(pages) > MAX_PAGES:
        raise PaperError(f"一份纸卷最多 {MAX_PAGES} 页。")
    llm = await load_llm_settings(db)
    if not vision_configured(llm):
        raise PaperError("还没有配置多模态模型，请到设置页填写。")

    for page in pages:
        page.status = "pending"
        page.error = ""
        page.error_kind = ""
        page.attempts = 0
    paper.status = "processing"
    paper.progress = 0.02
    paper.message = "准备识别"
    paper.error = ""
    await db.commit()
    _schedule_paper_task(paper.id, run_paper_job(paper.id))


async def retry_page(
    db: AsyncSession, paper: PaperGrading, page_id: str
) -> None:
    page = await db.get(PaperPage, page_id)
    if page is None or page.paper_id != paper.id:
        raise PaperError("这一页不存在。")
    if paper.status in {"processing", "committing"} or _paper_active(paper.id):
        raise PaperError("纸卷正在识别或入库中，请稍候。")
    page.status = "pending"
    page.error = ""
    page.error_kind = ""
    page.attempts = 0
    paper.status = "processing"
    paper.progress = 0.02
    paper.message = f"重新识别第 {page.order_index} 页"
    paper.error = ""
    await db.commit()
    _schedule_paper_task(paper.id, run_paper_page(paper.id, page.id))


async def _process_page_with_retries(
    db: AsyncSession,
    paper_id: str,
    page_id: str,
    llm: LlmSettings,
    page_count: int,
) -> bool:
    """识别单页；临时性错误自动重试并记录状态，供崩溃后断点续跑。"""
    total_attempts = len(PAGE_RETRY_DELAYS) + 1
    for attempt in range(total_attempts):
        paper = await db.get(PaperGrading, paper_id)
        page = await db.get(PaperPage, page_id)
        if paper is None or page is None:
            return False
        page.attempts = (page.attempts or 0) + 1
        page.status = "processing"
        page.error = ""
        page.error_kind = ""
        if paper.status != "processing":
            paper.status = "processing"
        if attempt:
            paper.message = (
                f"第 {page.order_index} 页识别异常，"
                f"正在自动重试（第 {attempt + 1}/{total_attempts} 次）"
            )
        paper.error = ""
        await db.commit()
        try:
            payload = await _extract_page(
                db, paper, page, llm, page_count
            )
            page.raw_json = json.dumps(payload, ensure_ascii=False)
            await _save_page_questions(db, paper, page, payload)
            page.status = "done"
            page.error = ""
            page.error_kind = ""
            await db.commit()
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "paper page %s attempt %s failed",
                page_id,
                attempt + 1,
                exc_info=True,
            )
            retryable = _is_retryable_error(exc)
            message = _error_text(exc)
            try:
                await db.rollback()
            except Exception:
                logger.warning("paper page rollback failed", exc_info=True)
            paper = await db.get(PaperGrading, paper_id)
            page = await db.get(PaperPage, page_id)
            if paper is None or page is None:
                return False
            if retryable and attempt + 1 < total_attempts:
                wait = PAGE_RETRY_DELAYS[attempt]
                page.status = "processing"
                page.error = message
                paper.message = (
                    f"第 {page.order_index} 页识别异常，"
                    f"{max(1, round(wait))} 秒后自动重试"
                )
                await db.commit()
                if wait > 0:
                    await asyncio.sleep(wait)
                continue
            exhausted = retryable and (page.attempts or 0) >= MAX_PAGE_ATTEMPTS
            page.status = "failed"
            page.error = message
            if not retryable:
                page.error_kind = "permanent"
            elif exhausted:
                page.error_kind = "exhausted"
            else:
                page.error_kind = "transient"
            await db.commit()
            return False
    return False


async def _mark_job_interrupted(
    db: AsyncSession, paper_id: str, exc: Exception
) -> None:
    message = _error_text(exc)
    retryable = _is_retryable_error(exc)
    try:
        await db.rollback()
    except Exception:
        logger.warning("paper job rollback failed", exc_info=True)
    paper = await db.get(PaperGrading, paper_id)
    if paper is None or paper.status in {"committed", "committing"}:
        return
    pages = list(
        (
            await db.execute(
                select(PaperPage).where(
                    PaperPage.paper_id == paper_id,
                    PaperPage.status == "processing",
                )
            )
        ).scalars()
    )
    for page in pages:
        page.status = "failed"
        page.error = message
        page.error_kind = "transient" if retryable else "permanent"
    paper.status = "failed"
    paper.progress = 1.0
    if retryable:
        paper.message = "识别中断，稍后自动重试"
        paper.error = f"识别任务异常中断，系统会自动重试：{message}"
    elif isinstance(exc, PaperError):
        paper.message = "识别失败"
        paper.error = message or "识别失败"
    else:
        paper.message = "识别失败"
        paper.error = f"识别失败：{message}"
    await db.commit()


async def run_paper_page(paper_id: str, page_id: str) -> None:
    async with SessionLocal() as db:
        paper = await db.get(PaperGrading, paper_id)
        page = await db.get(PaperPage, page_id)
        if paper is None or page is None:
            return
        try:
            llm = await load_llm_settings(db)
            if not vision_configured(llm):
                raise PaperError("还没有配置多模态模型，请到设置页填写。")
            pages = list(
                (
                    await db.execute(
                        select(PaperPage).where(
                            PaperPage.paper_id == paper.id
                        )
                    )
                ).scalars()
            )
            paper.model = resolve_vision_endpoint(llm).model
            await db.commit()
            ok = await _process_page_with_retries(
                db, paper_id, page_id, llm, len(pages)
            )
            paper = await db.get(PaperGrading, paper_id)
            if paper is None:
                return
            paper.progress = max(paper.progress or 0.0, 0.6 if ok else 0.05)
            await db.commit()
            await _finalize_paper(db, paper)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("paper page retry job failed: %s", paper_id)
            await _mark_job_interrupted(db, paper_id, exc)


async def run_paper_job(paper_id: str) -> None:
    async with SessionLocal() as db:
        paper = await db.get(PaperGrading, paper_id)
        if paper is None:
            return
        try:
            llm = await load_llm_settings(db)
            if not vision_configured(llm):
                raise PaperError("还没有配置多模态模型，请到设置页填写。")
            pages = list(
                (
                    await db.execute(
                        select(PaperPage)
                        .where(PaperPage.paper_id == paper.id)
                        .order_by(PaperPage.order_index)
                    )
                ).scalars()
            )
            if not pages:
                raise PaperError("没有找到试卷照片，请重新上传。")
            paper.model = resolve_vision_endpoint(llm).model
            if paper.status != "processing":
                paper.status = "processing"
            paper.error = ""
            await db.commit()

            total = len(pages)
            page_ids = [item.id for item in pages]
            for index, page_id in enumerate(page_ids):
                page = await db.get(PaperPage, page_id)
                paper = await db.get(PaperGrading, paper_id)
                if paper is None or page is None:
                    return
                if page.status == "done":
                    continue
                paper.progress = max(
                    paper.progress or 0.0, 0.05 + 0.75 * index / total
                )
                paper.message = f"识别第 {index + 1}/{total} 页"
                await db.commit()
                ok = await _process_page_with_retries(
                    db, paper_id, page_id, llm, total
                )
                paper = await db.get(PaperGrading, paper_id)
                if paper is None:
                    return
                paper.progress = 0.05 + 0.75 * (index + 1) / total
                paper.message = (
                    f"完成第 {index + 1}/{total} 页"
                    if ok
                    else f"第 {index + 1}/{total} 页暂未完成"
                )
                await db.commit()

            paper = await db.get(PaperGrading, paper_id)
            if paper is None:
                return
            await _finalize_paper(db, paper)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("paper job failed: %s", paper_id)
            await _mark_job_interrupted(db, paper_id, exc)


def _paper_active(paper_id: str) -> bool:
    task = _paper_tasks.get(paper_id)
    return task is not None and not task.done()


async def recover_paper_jobs() -> int:
    """恢复因断网、后台崩溃或任务丢失而停在半路的纸卷识别/入库任务。"""
    jobs: list[str] = []
    commits: list[str] = []
    now = utcnow()
    async with SessionLocal() as db:
        papers = list(
            (
                await db.execute(
                    select(PaperGrading).where(
                        PaperGrading.status.in_(
                            ["processing", "committing", "needs_review", "failed"]
                        )
                    )
                )
            ).scalars()
        )
        for paper in papers:
            if _paper_active(paper.id):
                continue
            if paper.status == "processing":
                pages = list(
                    (
                        await db.execute(
                            select(PaperPage).where(
                                PaperPage.paper_id == paper.id
                            )
                        )
                    ).scalars()
                )
                for page in pages:
                    if page.status == "processing":
                        page.status = "pending"
                        page.error = ""
                        page.error_kind = ""
                paper.message = "识别任务中断，正在自动恢复"
                paper.error = ""
                jobs.append(paper.id)
                continue
            if paper.status == "committing":
                paper.message = "入库任务中断，正在自动恢复"
                paper.error = ""
                commits.append(paper.id)
                continue

            pages = list(
                (
                    await db.execute(
                        select(PaperPage).where(
                            PaperPage.paper_id == paper.id,
                            PaperPage.status == "failed",
                        )
                    )
                ).scalars()
            )
            pending = [page for page in pages if page_auto_retry_pending(page)]
            if not pending:
                continue
            updated = paper.updated_at
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=UTC)
            elapsed = (now - updated).total_seconds()
            due = False
            for page in pending:
                delay = _auto_retry_delay(page.attempts or 0)
                if delay is not None and elapsed >= delay:
                    due = True
                    break
            if not due:
                continue
            for page in pending:
                page.status = "pending"
                page.error = ""
                page.error_kind = ""
            paper.status = "processing"
            paper.progress = max(
                0.05, min(paper.progress or 0.05, 0.9)
            )
            paper.message = "网络或后台恢复，正在自动重试失败页"
            paper.error = ""
            jobs.append(paper.id)
        await db.commit()
    for paper_id in jobs:
        _schedule_paper_task(paper_id, run_paper_job(paper_id))
    for paper_id in commits:
        _schedule_paper_task(paper_id, run_paper_commit(paper_id))
    return len(jobs) + len(commits)


async def paper_recovery_loop() -> None:
    while True:
        await asyncio.sleep(PAPER_RECOVERY_INTERVAL)
        try:
            await recover_paper_jobs()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("paper recovery scan failed")


async def _extract_page(
    db: AsyncSession,
    paper: PaperGrading,
    page: PaperPage,
    llm: LlmSettings,
    page_count: int,
) -> dict:
    processed = _resolve(page.processed_path)
    if not processed.is_file():
        raise PaperError("处理后的页面图片不存在，请重试这一页。")
    prompt = PAGE_PROMPT.format(
        subject=paper.subject,
        module=paper.module or "未指定",
        page_no=page.order_index,
        page_count=page_count,
    )
    if not paper.module:
        prompt = prompt.replace("模块：未指定\n", "")
    result = await vision_json(
        llm,
        system=SYSTEM_PROMPT,
        prompt=prompt,
        image_paths=[processed],
        session_hint=f"paper:{paper.id}:{page.id}",
    )
    await _record_vision_usage(db, paper, llm, result)

    if result.truncated:
        bands = await asyncio.to_thread(
            split_bands,
            processed,
            UPLOAD_DIR / "paper" / paper.id / "bands" / page.id,
        )
        questions: list[dict] = []
        warnings: list[str] = []
        for band_index, (band_path, top, height) in enumerate(bands, start=1):
            band_result = await vision_json(
                llm,
                system=SYSTEM_PROMPT,
                prompt=prompt + "\n\n" + BAND_PROMPT.format(
                    band_no=band_index, band_count=len(bands)
                ),
                image_paths=[band_path],
                session_hint=f"paper:{paper.id}:{page.id}:band{band_index}",
            )
            await _record_vision_usage(db, paper, llm, band_result)
            for raw in band_result.payload.get("questions") or []:
                if not isinstance(raw, dict):
                    continue
                bbox = raw.get("bbox")
                if isinstance(bbox, list) and len(bbox) == 4:
                    try:
                        x1, y1, x2, y2 = (float(v) for v in bbox)
                        raw["bbox"] = [
                            x1,
                            top + y1 * height,
                            x2,
                            top + y2 * height,
                        ]
                    except (TypeError, ValueError):
                        raw["bbox"] = []
                questions.append(raw)
            warnings.extend(
                str(item) for item in band_result.payload.get("page_warnings") or []
            )
        payload = {"questions": questions, "page_warnings": warnings}
    else:
        payload = result.payload or {}

    normalized = [
        item
        for raw in payload.get("questions") or []
        if (item := _normalize_question(raw, paper, page))
    ]
    normalized = _merge_questions(normalized)
    return {
        "page_warnings": [
            str(item)[:200] for item in payload.get("page_warnings") or []
        ][:10],
        "questions": normalized,
    }


async def _record_vision_usage(
    db: AsyncSession, paper: PaperGrading, llm: LlmSettings, result
) -> None:
    if result.prompt_tokens == 0 and result.completion_tokens == 0:
        return
    endpoint = resolve_vision_endpoint(llm)
    await record_usage(
        db,
        user_id=paper.user_id,
        session_id=paper.id,
        role="paper",
        model=result.model,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        llm=llm,
        api_base=endpoint.api_base,
    )
    await db.commit()


async def _save_page_questions(
    db: AsyncSession,
    paper: PaperGrading,
    page: PaperPage,
    payload: dict,
) -> None:
    await db.execute(
        delete(PaperQuestion).where(PaperQuestion.page_id == page.id)
    )
    processed = _resolve(page.processed_path)
    crops_dir = UPLOAD_DIR / "paper" / paper.id / "crops"
    for index, item in enumerate(payload.get("questions") or []):
        pq_id = uuid.uuid4().hex
        crop_path = crops_dir / f"{pq_id}.jpg"
        crop_saved = await asyncio.to_thread(
            crop_question,
            processed,
            crop_path,
            _loads(item["bbox_json"], []),
        )
        if not crop_saved:
            crop_saved = await asyncio.to_thread(
                crop_question, processed, crop_path, None
            )
        db.add(
            PaperQuestion(
                id=pq_id,
                paper_id=paper.id,
                page_id=page.id,
                order_index=page.order_index * 1000 + index,
                number=item["number"],
                type=item["type"],
                stem=item["stem"],
                options_json=item["options_json"],
                student_answer_json=item["student_answer_json"],
                correct_answer_json=item["correct_answer_json"],
                rubric_json=item["rubric_json"],
                score=item["score"],
                max_score=item["max_score"],
                comment=item["comment"],
                confidence=item["confidence"],
                warnings_json=item["warnings_json"],
                bbox_json=item["bbox_json"],
                has_figure=item["has_figure"],
                crop_path=_relative(crop_path) if crop_saved else "",
                module=item["module"],
                tags_json=item["tags_json"],
            )
        )
    await db.commit()


async def _finalize_paper(db: AsyncSession, paper: PaperGrading) -> None:
    questions = list(
        (
            await db.execute(
                select(PaperQuestion)
                .where(PaperQuestion.paper_id == paper.id)
                .order_by(PaperQuestion.order_index)
            )
        ).scalars()
    )
    pages = list(
        (
            await db.execute(
                select(PaperPage)
                .where(PaperPage.paper_id == paper.id)
                .order_by(PaperPage.order_index)
            )
        ).scalars()
    )
    failed_pages = [page for page in pages if page.status == "failed"]
    auto_pages = [page for page in failed_pages if page_auto_retry_pending(page)]
    numbers = "、".join(str(page.order_index) for page in failed_pages)
    auto_numbers = "、".join(str(page.order_index) for page in auto_pages)
    if not questions:
        paper.status = "failed"
        paper.progress = 1.0
        if auto_pages:
            paper.message = "识别中断，稍后自动重试"
            paper.error = f"第 {numbers} 页识别中断，系统会自动重试。"
        elif failed_pages:
            paper.message = "识别失败"
            error = next(
                (page.error for page in failed_pages if page.error), ""
            )
            paper.error = (
                f"识别失败：{error}"
                if error
                else "没有识别到题目，请检查照片是否清晰、方向是否正确。"
            )
        else:
            paper.message = "识别失败"
            paper.error = "没有识别到题目，请检查照片是否清晰、方向是否正确。"
        await db.commit()
        return

    for index, question in enumerate(questions):
        question.order_index = index

    prepared = await load_prepared_points(db)
    if prepared:
        for question in questions:
            try:
                options = _loads(question.options_json, [])
                text = " ".join(
                    [question.stem]
                    + [
                        str(item.get("text") or "")
                        for item in options
                        if isinstance(item, dict)
                    ]
                )
                tag = tag_text_multi(text, prepared)
                candidates = [
                    {
                        "id": label.knowledge_point_id,
                        "name": label.knowledge_point_name,
                        "score": round(label.score, 3),
                    }
                    for label in tag.labels[:3]
                ]
                question.kp_candidates_json = json.dumps(
                    candidates, ensure_ascii=False
                )
                if (
                    not question.knowledge_point_id
                    and candidates
                    and candidates[0]["score"] >= 0.35
                ):
                    question.knowledge_point_id = candidates[0]["id"]
                    question.knowledge_point_name = candidates[0]["name"]
                if _loads(question.tags_json, []) == [] and tag.labels:
                    question.tags_json = json.dumps(
                        _normalize_tags(tag.labels[0].tags),
                        ensure_ascii=False,
                    )
            except Exception:
                logger.warning("paper kp suggestion failed", exc_info=True)

    paper.status = "needs_review"
    paper.progress = 1.0
    if auto_pages:
        paper.message = (
            f"识别到 {len(questions)} 道题，{len(failed_pages)} 页异常，稍后自动重试"
        )
        paper.error = f"第 {auto_numbers} 页识别中断，系统会自动重试。"
    elif failed_pages:
        paper.message = f"识别到 {len(questions)} 道题，{len(failed_pages)} 页失败"
        paper.error = f"第 {numbers} 页识别失败，请检查照片后手动重试。"
    else:
        paper.message = f"识别到 {len(questions)} 道题，等待确认"
        paper.error = ""
    await db.commit()


async def update_question(
    db: AsyncSession,
    paper: PaperGrading,
    question_id: str,
    payload: dict,
) -> PaperQuestion:
    question = await db.get(PaperQuestion, question_id)
    if question is None or question.paper_id != paper.id:
        raise PaperError("这道题不存在。")
    if paper.status == "committing":
        raise PaperError("正在提交，暂时不能修改。")

    if "stem" in payload and payload["stem"] is not None:
        question.stem = str(payload["stem"]).strip()[:4000]
    if "type" in payload and payload["type"] is not None:
        qtype = str(payload["type"]).lower()
        if qtype in {"single", "multiple", "short"}:
            question.type = qtype
    if "options" in payload and payload["options"] is not None:
        question.options_json = json.dumps(
            _normalize_options(payload["options"]), ensure_ascii=False
        )
    for field, attr in (
        ("student_answer", "student_answer_json"),
        ("correct_answer", "correct_answer_json"),
    ):
        if field in payload and payload[field] is not None:
            setattr(
                question,
                attr,
                json.dumps(
                    _normalize_answer(payload[field]), ensure_ascii=False
                ),
            )
    if "rubric" in payload and payload["rubric"] is not None:
        question.rubric_json = json.dumps(
            _normalize_rubric(payload["rubric"], question.max_score),
            ensure_ascii=False,
        )
    if "max_score" in payload and payload["max_score"] is not None:
        question.max_score = round(
            max(0.5, min(50.0, _to_float(payload["max_score"], question.max_score))),
            1,
        )
    if "score" in payload and payload["score"] is not None:
        question.score = round(
            max(0.0, min(question.max_score, _to_float(payload["score"], 0.0))),
            1,
        )
    if "comment" in payload and payload["comment"] is not None:
        question.comment = str(payload["comment"]).strip()[:1000]
    if "module" in payload and payload["module"] is not None:
        question.module = str(payload["module"]).strip()[:64]
    if "tags" in payload and payload["tags"] is not None:
        question.tags_json = json.dumps(
            _normalize_tags(
                [
                    str(item).strip()
                    for item in payload["tags"]
                    if str(item).strip()
                ]
            ),
            ensure_ascii=False,
        )
    if "included" in payload and payload["included"] is not None:
        question.included = bool(payload["included"])
    if "knowledge_point_id" in payload:
        kp_id = str(payload["knowledge_point_id"] or "").strip()
        if kp_id:
            point = await db.get(KnowledgePoint, kp_id)
            if point is None:
                raise PaperError("知识点不存在。")
            question.knowledge_point_id = point.id
            question.knowledge_point_name = point.name
        else:
            question.knowledge_point_id = ""
            question.knowledge_point_name = ""
    question.status = "edited"
    await db.commit()
    await db.refresh(question)
    return question


async def start_commit(db: AsyncSession, paper: PaperGrading) -> None:
    if paper.status == "committed":
        return
    if paper.status == "committing":
        return
    if paper.status not in {"needs_review", "failed"}:
        raise PaperError("这份纸卷还没有完成识别，不能提交。")
    included = list(
        (
            await db.execute(
                select(PaperQuestion).where(
                    PaperQuestion.paper_id == paper.id,
                    PaperQuestion.included.is_(True),
                )
            )
        ).scalars()
    )
    if not included:
        raise PaperError("至少选一道题入库。")
    paper.status = "committing"
    paper.progress = 0.01
    paper.message = "正在写入题库和学情"
    paper.error = ""
    await db.commit()
    _schedule_paper_task(paper.id, run_paper_commit(paper.id))


def _answer_value(question: PaperQuestion, *, student: bool) -> str:
    data = _loads(
        question.student_answer_json
        if student
        else question.correct_answer_json,
        {},
    )
    stored = data.get("value")
    value = "".join(answer_choices(stored)) if isinstance(stored, list) else str(stored or "").strip()
    text = str(data.get("text") or "").strip()
    reference = str(data.get("reference") or "").strip()
    if question.type == "short":
        return (text or value or reference).strip()
    return (value or text or reference).strip().upper()


def _question_json(question: PaperQuestion) -> tuple[str, str]:
    correct = _answer_value(question, student=False)
    answer_json = json.dumps(answer_payload(question.type, correct), ensure_ascii=False)
    return question.options_json, answer_json


def _copy_question_image(question: PaperQuestion, question_id: str) -> str:
    if not question.crop_path:
        return ""
    try:
        source = _resolve(question.crop_path)
    except PaperError:
        return ""
    if not source.is_file():
        return ""
    target_dir = UPLOAD_DIR / "questions"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{question_id}.jpg"
    shutil.copyfile(source, target)
    return _relative(target)


async def run_paper_commit(paper_id: str) -> None:
    async with SessionLocal() as db:
        paper = await db.get(PaperGrading, paper_id)
        if paper is None or paper.status == "committed":
            return
        try:
            included = list(
                (
                    await db.execute(
                        select(PaperQuestion)
                        .where(
                            PaperQuestion.paper_id == paper.id,
                            PaperQuestion.included.is_(True),
                        )
                        .order_by(PaperQuestion.order_index)
                    )
                ).scalars()
            )
            if not included:
                raise PaperError("至少选一道题入库。")

            prepared: list[tuple[PaperQuestion, Question]] = []
            duplicates = 0
            skipped = 0
            used_ids: set[str] = set()
            for item in included:
                options_json, answer_json = _question_json(item)
                ok, reason = check_question(
                    qtype=item.type,
                    stem=item.stem,
                    options_json=options_json,
                    answer_json=answer_json,
                    rubric_json=item.rubric_json,
                )
                if not ok:
                    item.status = "skipped"
                    item.included = False
                    skipped += 1
                    logger.warning("paper question skipped: %s", reason)
                    continue
                if not item.knowledge_point_id:
                    item.status = "skipped"
                    item.included = False
                    skipped += 1
                    continue
                point = await db.get(KnowledgePoint, item.knowledge_point_id)
                if point is None or point.level < 2:
                    item.status = "skipped"
                    item.included = False
                    skipped += 1
                    continue

                content_hash = text_fingerprint(item.stem, options_json)
                comparable = item.type != "short" and not requires_question_image(item.stem, options_json)
                existing = None
                if comparable:
                    existing = await db.scalar(
                        select(Question)
                        .where(
                            Question.content_hash == content_hash,
                            Question.quality_status == "approved",
                            Question.type == item.type,
                            Question.subject == paper.subject,
                            Question.module == (item.module or paper.module),
                            Question.paper_set_id == "",
                            Question.answer_json == answer_json,
                            Question.id.not_in(used_ids),
                        )
                        .limit(1)
                    )
                if existing is not None:
                    question = existing
                    duplicates += 1
                else:
                    question_id = f"q-paper-{uuid.uuid4().hex[:16]}"
                    question = Question(
                        id=question_id,
                        type=item.type,
                        subject=paper.subject,
                        module=item.module or paper.module,
                        knowledge_point_id=point.id,
                        knowledge_point_name=point.name,
                        stem=item.stem,
                        options_json=options_json,
                        answer_json=answer_json,
                        rubric_json=item.rubric_json,
                        explanation=item.comment,
                        difficulty=3,
                        source="paper",
                        tags_json=item.tags_json,
                        material_id="",
                        content_hash=content_hash,
                        paper_id=paper.id,
                        quality_status="approved",
                        image_path=_copy_question_image(item, question_id),
                    )
                    db.add(question)
                    await db.flush()
                item.question_id = question.id
                item.status = "committed"
                used_ids.add(question.id)
                prepared.append((item, question))

            if not prepared:
                raise PaperError("没有可入库的题目，请检查答案和知识点。")

            exam = Exam(
                id=uuid.uuid4().hex,
                title=paper.title or "纸卷批改",
                subject=paper.subject,
                module=paper.module,
                question_count=len(prepared),
                duration_minutes=paper.duration_minutes or 0,
                difficulty="mixed",
                config_json=json.dumps(
                    {"source": "paper", "paper_grading_id": paper.id},
                    ensure_ascii=False,
                ),
                blueprint_json="{}",
                status="ready",
                source="paper",
            )
            db.add(exam)
            await db.flush()

            attempt = Attempt(
                id=uuid.uuid4().hex,
                exam_id=exam.id,
                user_id=paper.user_id,
                status="grading",
                started_at=utcnow()
                - timedelta(minutes=paper.duration_minutes or 0),
                submitted_at=utcnow(),
                total_score=sum(item.max_score for item, _ in prepared),
            )
            db.add(attempt)

            prescored: dict[str, dict] = {}
            for index, (item, question) in enumerate(prepared):
                link = ExamQuestion(
                    id=uuid.uuid4().hex,
                    exam_id=exam.id,
                    question_id=question.id,
                    order_index=index,
                    score=item.max_score,
                )
                db.add(link)
                student = _answer_value(item, student=True)
                response = list(answer_choices(student)) if item.type == "multiple" else student
                db.add(
                    Answer(
                        id=uuid.uuid4().hex,
                        attempt_id=attempt.id,
                        question_id=question.id,
                        response_json=json.dumps(response, ensure_ascii=False),
                        max_score=item.max_score,
                    )
                )
                correct = _answer_value(item, student=False)
                if item.type == "short":
                    is_correct = item.score >= item.max_score * 0.6
                else:
                    picked = answer_choices(student)
                    is_correct = bool(picked) and picked == answer_choices(correct)
                prescored[question.id] = {
                    "score": item.score,
                    "is_correct": is_correct,
                    "comment": item.comment,
                }
            await db.flush()

            rows = list(
                (
                    await db.execute(
                        select(ExamQuestion, Question)
                        .join(Question, ExamQuestion.question_id == Question.id)
                        .where(ExamQuestion.exam_id == exam.id)
                        .order_by(ExamQuestion.order_index)
                    )
                ).all()
            )
            answers = list(
                (
                    await db.execute(
                        select(Answer).where(Answer.attempt_id == attempt.id)
                    )
                ).scalars()
            )
            report = await grade_attempt(
                db,
                attempt,
                exam,
                rows,
                answers,
                prescored=prescored,
                enrich=False,
                commit=False,
            )
            attempt.status = "graded"
            attempt.report_json = json.dumps(report, ensure_ascii=False)
            paper.status = "committed"
            paper.progress = 1.0
            paper.message = "已完成并同步学情"
            paper.result_json = json.dumps(
                {
                    "exam_id": exam.id,
                    "attempt_id": attempt.id,
                    "imported": len(prepared),
                    "duplicates": duplicates,
                    "skipped": skipped,
                },
                ensure_ascii=False,
            )
            existing_notice = (
                await db.execute(
                    select(Notification).where(
                        Notification.dedupe_key == f"paper:{paper.id}"
                    )
                )
            ).scalar_one_or_none()
            if existing_notice is None:
                db.add(
                    Notification(
                        id=uuid.uuid4().hex,
                        user_id=paper.user_id,
                        type="paper_graded",
                        title="纸卷批改完成",
                        body=(
                            f"{paper.title}：得分 "
                            f"{report.get('score', 0)}/{report.get('total_score', 0)}，"
                            f"已入库 {len(prepared)} 道题。"
                        ),
                        link=f"/exams/{exam.id}/report/{attempt.id}",
                        dedupe_key=f"paper:{paper.id}",
                    )
                )
            await db.commit()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("paper commit failed")
            try:
                await db.rollback()
            except Exception:
                logger.warning("paper commit rollback failed", exc_info=True)
            paper = await db.get(PaperGrading, paper_id)
            if paper is not None and paper.status != "committed":
                if _is_retryable_error(exc):
                    paper.status = "committing"
                    paper.message = "入库暂时中断，稍后自动重试"
                    paper.error = f"入库中断，系统会自动重试：{_error_text(exc)}"
                else:
                    paper.status = "failed"
                    paper.progress = 1.0
                    paper.message = "提交失败"
                    paper.error = _error_text(exc)
                await db.commit()
