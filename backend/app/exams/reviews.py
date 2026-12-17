"""On-demand review of graded mistakes, including questions shown from the original PDF."""

import asyncio
import json
import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pymupdf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Answer, Attempt, Exam, Job, Material, PaperSet, Question
from app.db.session import SessionLocal
from app.exams.paper_review_evidence import check_transcript, evidence_lines
from app.exams.teaching import generate_teaching, skill_guidance
from app.rag.ocr import ocr_image
from app.rag.page_images import render_pages
from app.schemas.settings import LlmSettings
from app.services.llm import MATH_FORMAT
from app.services.paper_images import crop_question
from app.services.paper_set_pdf import original_pdf_path
from app.services.question_assets import PAPER_ORIGINAL_SOURCE
from app.services.settings_service import load_llm_settings
from app.services.skill_matching import (
    load_skill_index,
    match_question_skills,
    match_teaching_skills,
    skill_belongs_to_question,
)
from app.services.study_jobs import PAPER_REVIEW, _checkpoint, enqueue_job, job_result, retry_job
from app.services.vision import VisionError, VisionNotConfigured, vision_json
from app.services.vision_questions import _normalize_bbox

logger = logging.getLogger(__name__)
_jobs: dict[str, asyncio.Task] = {}
_review_slots = asyncio.Semaphore(2)
_legacy_note = "按套卷答案册的原题号判分。"
_evidence_key = "source_evidence"
_incomplete_conclusion = re.compile(r"无法(?:从[^。！？」]{1,35})?(?:推出|得出|求出|确定)|(?:信息|数据)不足")


class ReviewError(RuntimeError):
    pass


def _is_reviewable(feedback: dict) -> bool:
    return (
        feedback.get("is_correct") is False
        and feedback.get("gradable") is not False
        and feedback.get("comment") != "这道题缺少有效答案，无法评分。"
    )


def _status(answer_id: str, raw: str) -> dict:
    if answer_id in _jobs:
        return {"status": "running"}
    return _saved_review(json.loads(raw or "{}"))


def _saved_review(feedback: dict) -> dict:
    review = feedback.get("review") or {"status": "idle"}
    explanation = review.get("explanation") or ""
    if review.get("transcript_verified") and not _has_conclusion(explanation):
        return {
            **{key: value for key, value in review.items() if key not in {"skills", "transcript_verified"}},
            "status": "needs_review",
            "message": "已有取数，但上次解析没有给出可核对的结论。",
            "draft_explanation": explanation,
        }
    return review


def _has_conclusion(explanation: str) -> bool:
    end = re.split(r"[。！？\n]", explanation.strip().rstrip("。！？"))[-1]
    return bool(end and not _incomplete_conclusion.search(end))


async def _paper_jobs(db: AsyncSession, user_id: str, answer_ids: list[str]) -> dict[str, Job]:
    keys = {
        json.dumps({"answer_id": answer_id, "user_id": user_id}, ensure_ascii=False, sort_keys=True): answer_id
        for answer_id in answer_ids
    }
    if not keys:
        return {}
    jobs = await db.scalars(select(Job).where(Job.type == PAPER_REVIEW, Job.payload_json.in_(keys)))
    return {keys[job.payload_json]: job for job in jobs}


def _paper_status(review: dict, job: Job | None) -> dict:
    if job is None:
        return review
    if job.status in {"pending", "processing"}:
        return {**review, "status": "running"}
    if job.status == "failed":
        failure = job_result(job).get("review") or {"status": "failed", "message": job.error}
        if review["status"] != "ready":
            return failure
        return {**review, "skill_message": review.get("skill_message") or failure.get("message")}
    return review


def _scoped_feedback(question: Question, feedback: dict, review: dict, index: dict, by_id: dict) -> tuple[dict, bool]:
    def valid(skills: list[dict]) -> list[dict]:
        return [
            skill for skill in skills
            if isinstance(skill, dict) and skill.get("id") in by_id
            and skill_belongs_to_question(by_id[skill["id"]], question)
        ]

    if question.source == PAPER_ORIGINAL_SOURCE:
        if "skills" in review:
            review = {**review, "skills": valid(review["skills"])}
        feedback["skills"] = review.get("skills", [])
        feedback.pop("skill_usage", None)
        return review, False

    saved = feedback.get("skills") or []
    if len(valid(saved)) == len(saved):
        return review, False
    feedback["skills"] = match_question_skills(question, index)
    feedback.pop("skill_usage", None)
    if review["status"] == "ready":
        review = {"status": "needs_review", "message": "上次解析引用了不适用的技能，请重试解析。"}
    return review, True


async def attach_reviews(db: AsyncSession, attempt: Attempt, report: dict) -> None:
    answers = {
        answer.question_id: (answer, question)
        for answer, question in await db.execute(
            select(Answer, Question).join(Question, Answer.question_id == Question.id)
            .where(Answer.attempt_id == attempt.id)
        )
    }
    index = await load_skill_index(db)
    by_id = {skill["id"]: skill for group in index.values() for skill in group}
    allowed_skill_changes = set()
    jobs = await _paper_jobs(
        db, attempt.user_id, [answer.id for answer, question in answers.values() if question.source == PAPER_ORIGINAL_SOURCE],
    )
    count = 0
    for feedback in report.get("questions", []):
        if feedback.get("explanation") == _legacy_note:
            feedback["explanation"] = ""
        record = answers.get(feedback["question_id"])
        if record is None:
            continue
        answer, question = record
        review = _paper_status(_status(answer.id, answer.feedback_json), jobs.get(answer.id))
        stored = {**feedback, **json.loads(answer.feedback_json or "{}")}
        review, changed = _scoped_feedback(question, stored, review, index, by_id)
        if changed or feedback.get("skills") != stored.get("skills") or question.source == PAPER_ORIGINAL_SOURCE:
            feedback.pop("skill_usage", None)
        feedback["skills"] = stored.get("skills", [])
        allowed_skill_changes.update(skill["id"] for skill in feedback.get("skills", []))
        if question.source == PAPER_ORIGINAL_SOURCE:
            feedback["use_original_pdf"] = True
        if _is_reviewable(feedback):
            count += 1
            feedback["review"] = review
    report["skill_changes"] = [
        change for change in report.get("skill_changes", []) if change["skill_id"] in allowed_skill_changes
    ]
    report["error_book_added"] = count


async def list_mistakes(db: AsyncSession, user_id: str) -> list[dict]:
    rows = await db.execute(
        select(
            Answer.id,
            Answer.feedback_json,
            Answer.question_id,
            Attempt.id,
            Attempt.submitted_at,
            Exam.id,
            Exam.title,
            Question,
        )
        .join(Attempt, Answer.attempt_id == Attempt.id)
        .join(Exam, Attempt.exam_id == Exam.id)
        .join(Question, Question.id == Answer.question_id)
        .where(Attempt.user_id == user_id, Attempt.status == "graded", Answer.is_correct.is_(False))
        .order_by(Attempt.submitted_at.desc(), Attempt.id, Answer.question_id)
    )
    records = rows.all()
    index = await load_skill_index(db)
    by_id = {skill["id"]: skill for group in index.values() for skill in group}
    jobs = await _paper_jobs(db, user_id, [row[0] for row in records if row[-1].source == PAPER_ORIGINAL_SOURCE])
    mistakes: dict[str, dict] = {}
    for answer_id, raw, question_id, attempt_id, when, exam_id, title, question in records:
        feedback = json.loads(raw or "{}")
        if not _is_reviewable(feedback):
            continue
        if item := mistakes.get(question_id):
            item["times_wrong"] += 1
            continue
        review = _paper_status(_status(answer_id, raw), jobs.get(answer_id))
        review, _ = _scoped_feedback(question, feedback, review, index, by_id)
        skills = feedback.get("skills", [])
        mistakes[question_id] = {
            "question_id": question_id,
            "attempt_id": attempt_id,
            "exam_id": exam_id,
            "exam_title": title,
            "question_no": feedback.get("question_no") or None,
            "stem": feedback.get("stem", ""),
            "user_answer": feedback.get("user_answer"),
            "correct_answer": feedback.get("correct_answer"),
            "times_wrong": 1,
            "submitted_at": when.isoformat() if when else None,
            "review_status": review["status"],
            "review": review,
            "skill_names": [skill["name"] for skill in skills],
        }
    return list(mistakes.values())


async def question_review(
    db: AsyncSession, attempt_id: str, question_id: str, user_id: str, *, start: bool = False, reread: bool = False
) -> dict:
    record = (await db.execute(
        select(Answer, Question)
        .join(Attempt, Answer.attempt_id == Attempt.id)
        .join(Question, Answer.question_id == Question.id)
        .where(
            Attempt.id == attempt_id,
            Attempt.user_id == user_id,
            Attempt.status == "graded",
            Answer.question_id == question_id,
            Answer.is_correct.is_(False),
        )
    )).one_or_none()
    if record is None:
        raise ReviewError("没有找到可解析的错题。")
    answer, question = record
    feedback = json.loads(answer.feedback_json or "{}")
    if not _is_reviewable(feedback):
        raise ReviewError("没有找到可解析的错题。")
    current = _status(answer.id, answer.feedback_json)
    index = await load_skill_index(db)
    by_id = {skill["id"]: skill for group in index.values() for skill in group}
    if question.source == PAPER_ORIGINAL_SOURCE:
        payload = {"answer_id": answer.id, "user_id": user_id}
        if start and (reread or current["status"] != "ready" or not current.get("transcript_verified")):
            job = await enqueue_job(db, PAPER_REVIEW, payload)
            if job.status == "failed":
                await retry_job(db, job, reset=reread)
            elif job.status == "completed" and (reread or not current.get("transcript_verified")):
                await retry_job(db, job, reset=reread, fallback=True)
        else:
            job = (await _paper_jobs(db, user_id, [answer.id])).get(answer.id)
        if job is not None and job.status in {"completed", "failed"}:
            # A worker may have committed after the initial answer read.
            await db.refresh(answer, ["feedback_json"])
            current = _status(answer.id, answer.feedback_json)
        review, _ = _scoped_feedback(question, feedback, _paper_status(current, job), index, by_id)
        return review

    current, changed = _scoped_feedback(question, feedback, current, index, by_id)
    if start and current["status"] in {"idle", "failed", "needs_review"}:
        if changed:
            feedback["review"] = current
            answer.feedback_json = json.dumps(feedback, ensure_ascii=False)
            await db.commit()
        _jobs[answer.id] = asyncio.create_task(_run_review(answer.id))
        return {"status": "running"}
    return current


async def _run_review(answer_id: str) -> None:
    try:
        async with _review_slots:
            try:
                async with asyncio.timeout(210):
                    review = await _generate_review(answer_id)
            except (ReviewError, VisionNotConfigured) as exc:
                review = {"status": "failed", "message": str(exc)}
            except TimeoutError:
                review = {"status": "failed", "message": "生成解析超时，可以重试。"}
            except Exception:
                logger.exception("review generation failed for answer %s", answer_id)
                review = {"status": "failed", "message": "暂时无法生成解析，可以重试。"}

            async with SessionLocal() as db:
                answer = await db.get(Answer, answer_id)
                if answer is not None:
                    feedback = json.loads(answer.feedback_json or "{}")
                    previous = _saved_review(feedback)
                    if previous.get("status") == "ready" and review["status"] != "ready":
                        review = {
                            **previous,
                            **{key: review[key] for key in (_evidence_key, "draft_explanation") if key in review},
                            "skill_message": review.get("message"),
                        }
                    feedback["review"] = review
                    answer.feedback_json = json.dumps(feedback, ensure_ascii=False)
                    await db.commit()
    except Exception:
        logger.exception("saving review failed for answer %s", answer_id)
    finally:
        _jobs.pop(answer_id, None)


async def run_paper_review_job(
    db: AsyncSession, job_id: str, token: str, payload: dict, result: dict,
) -> str:
    async def checkpoint() -> None:
        if not await _checkpoint(db, job_id, token, result):
            raise ReviewError("解析任务已由其他进程接手。")

    answer_id = payload["answer_id"]
    answer = await db.scalar(
        select(Answer).join(Attempt, Answer.attempt_id == Attempt.id)
        .where(Answer.id == answer_id, Attempt.user_id == payload["user_id"])
    )
    if answer is None:
        raise ReviewError("找不到这次作答。")
    await db.commit()
    try:
        review = await _generate_review(answer_id, stages=result, checkpoint=checkpoint)
    except (ReviewError, VisionError, VisionNotConfigured) as exc:
        review = {"status": "failed", "message": str(exc)}
    await db.refresh(answer)
    feedback = json.loads(answer.feedback_json)
    previous = _saved_review(feedback)
    if previous.get("status") == "ready" and review["status"] != "ready":
        feedback["review"] = {
            **previous,
            **{key: review[key] for key in (_evidence_key, "draft_explanation") if key in review},
            "skill_message": review.get("message"),
        }
    else:
        feedback["review"] = review
    answer.feedback_json = json.dumps(feedback, ensure_ascii=False)
    result["review"] = review
    return "completed" if review["status"] == "ready" else "failed"


async def _generate_review(
    answer_id: str, *, stages: dict | None = None,
    checkpoint: Callable[[], Awaitable[None]] | None = None,
) -> dict:
    async with SessionLocal() as db:
        answer = await db.get(Answer, answer_id)
        attempt = await db.get(Attempt, answer.attempt_id) if answer else None
        question = await db.get(Question, answer.question_id) if answer else None
        if not (answer and attempt and question):
            raise ReviewError("找不到这次作答。")
        feedback = json.loads(answer.feedback_json)
        existing = _saved_review(feedback)
        if existing.get("status") == "ready" and (
            question.source != PAPER_ORIGINAL_SOURCE or (stages is None and existing.get("transcript_verified"))
        ):
            return existing
        llm = await load_llm_settings(db)
        if question.source != PAPER_ORIGINAL_SOURCE:
            skills = match_question_skills(question, await load_skill_index(db))
            await db.close()
            response = feedback.get("user_answer")
            student_answer = (
                "、".join(map(str, response)) if isinstance(response, list) else str(response or "")
            )
            result = await generate_teaching(
                question,
                skills,
                student_answer,
                llm,
                context_text=feedback.get("context_text") or "",
            )
            if result is None or not result.explanation:
                raise ReviewError("未生成解析，请检查批改老师的模型设置后重试。")
            return {
                "status": "ready",
                "explanation": result.explanation,
                "variants": result.variants,
            }

        exam = await db.get(Exam, attempt.exam_id)
        paper_set = await db.get(PaperSet, question.paper_set_id)
        material = await db.get(Material, question.material_id)
        path = original_pdf_path(material)
        if exam is None or paper_set is None or path is None:
            raise ReviewError("找不到原卷 PDF，无法读取完整题目。")
        config = json.loads(exam.config_json or "{}")
        exam_id = exam.id
        first = config.get("start_page", paper_set.start_page)
        last = config.get("end_page", paper_set.end_page)
        number = question.question_no
        material_id = question.material_id
        set_data = json.loads(paper_set.raw_json or "{}")
        regions = _review_regions(set_data, number)
        item = next((item for item in set_data.get("questions", []) if item.get("no") == number), {})
        stem_hint = item.get("stem")
        index = await load_skill_index(db)
        candidates = [
            skill for group in index.values() for skill in group
            if skill_belongs_to_question(skill, question)
            and skill["status"] == "approved"
        ]
        candidates.sort(key=lambda skill: (skill["name"], skill["id"]))

    if type(first) is not int or type(last) is not int or not 1 <= first <= last or not number:
        raise ReviewError("原卷页范围或题号无效。")
    result = await _review_pdf(
        path,
        first,
        last,
        number,
        material_id,
        regions,
        feedback,
        llm,
        candidates,
        stem_hint=stem_hint if isinstance(stem_hint, str) else "",
        stages=stages, checkpoint=checkpoint,
    )
    if config.get("presentation") == "pdf":
        page = result.get("source_page")
        jump = (
            f"#page={page - first + 1}"
            if result.get("source_page_verified") and type(page) is int and first <= page <= last else ""
        )
        result["source_pdf_url"] = f"/api/exams/{exam_id}/source.pdf{jump}"
    return result


def _review_regions(payload: dict, number: int) -> list[tuple[int, list[float] | None]]:
    item = next((q for q in payload.get("questions", []) if q.get("no") == number), {})
    regions = list(item.get("regions") or [])
    if not regions and type(item.get("page")) is int:
        regions.append({"pdf_page": item["page"], "bbox": item.get("bbox")})
    group = item.get("material_group", -1)
    materials = payload.get("materials") or []
    shared = item.get("relocated_material") or []
    if not shared and type(group) is int and 0 <= group < len(materials) and isinstance(materials[group], dict):
        material = materials[group]
        shared = material.get("regions") or [
            {"pdf_page": page, "bbox": material.get("bbox")}
            for page in material.get("pages") or [] if type(page) is int
        ]
    regions.extend(shared)
    return [
        (region["pdf_page"], _normalize_bbox(region.get("bbox")))
        for region in regions if isinstance(region, dict) and type(region.get("pdf_page")) is int
    ]


def _review_images(
    path: Path, pages: list[int], folder: Path, dpi: int,
    regions: list[tuple[int, list[float] | None]],
) -> list[Path]:
    rendered = render_pages(path, pages, folder, dpi)
    if len(rendered) != len(pages):
        raise ReviewError("原卷页面读取失败，可以重试。")
    images = []
    for item in rendered:
        boxes = [box for page, box in regions if page == item.page]
        good_boxes = [box for box in boxes if box is not None]
        if good_boxes and len(good_boxes) == len(boxes):
            # Merge regions on one page so table headers and nearby question text remain together.
            bounds = [min(box[0] for box in good_boxes), min(box[1] for box in good_boxes),
                      max(box[2] for box in good_boxes), max(box[3] for box in good_boxes)]
            clip = folder / f"p{item.page:04d}-focus.jpg"
            if crop_question(item.path, clip, bounds, padding=0.08):
                images.append(clip)
                continue
        images.append(item.path)
    return images


def _text_page(path: Path, first: int, last: int, number: int) -> int | None:
    pattern = re.compile(rf"^\s*{number}\s*[.．、](?!\d)", re.MULTILINE)
    with pymupdf.open(path) as pdf:
        matches = [
            page
            for page in range(first, min(last, pdf.page_count) + 1)
            if pattern.search(pdf[page - 1].get_text(sort=True))
        ]
    return matches[0] if len(matches) == 1 else None


def _ocr_review_pages(
    path: Path, pages: list[int], folder: Path, number: int, stem: str,
) -> tuple[int | None, int | None]:
    """Locally verify old page hints using the printed number and a stem prefix."""
    def compact(value: str) -> str:
        return re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", value))

    expected = compact(stem)[:26]
    if len(expected) < 10:
        return None, None
    target = re.compile(rf"^\s*{number}\s*[.、:]\s*(.+)$", re.MULTILINE)
    group_header = re.compile(
        r"(?:根据|阅读)[^\n]{0,20}(?:材料|资料)[^\n]{0,8}(?:回答|作答)\s*(\d{1,3})\s*[~～〜—–－至-]\s*(\d{1,3})\s*题"
    )
    questions, groups = [], []
    for frame in render_pages(path, pages, folder, dpi=135):
        text = unicodedata.normalize("NFKC", ocr_image(frame.path)[0])
        for matched in target.finditer(text):
            observed = compact(matched[1])[:len(expected)]
            if len(observed) >= 10 and SequenceMatcher(None, expected, observed).ratio() >= 0.72:
                questions.append(frame.page)
                break
        if any(int(low) <= number <= int(high) for low, high in group_header.findall(text)):
            groups.append(frame.page)
    if len(questions) != 1:
        return None, None
    anchor = questions[0]
    preceding = [page for page in groups if page <= anchor]
    return anchor, max(preceding, default=None)


def _choices(value: Any) -> str:
    keys = value if isinstance(value, list) else [value]
    return "".join(sorted(str(key).strip().upper() for key in keys if key))


async def _review_pdf(
    path: Path,
    first: int,
    last: int,
    number: int,
    material_id: str,
    regions: list[tuple[int, list[float] | None]],
    feedback: dict,
    llm: LlmSettings,
    candidates: list[dict],
    *,
    stem_hint: str = "",
    stages: dict | None = None,
    checkpoint: Callable[[], Awaitable[None]] | None = None,
) -> dict:
    stages = stages if stages is not None else {}
    with TemporaryDirectory(prefix="exam-review-") as directory:
        folder = Path(directory)
        if evidence := stages.get("transcript"):
            pages = evidence["pages"]
            images = await asyncio.to_thread(
                _review_images, path, pages, folder, evidence["dpi"], evidence["regions"],
            )
            solved = await _solve_transcript(
                evidence["data"], feedback, llm, candidates, f"exam-review:{material_id}:{number}",
                number=number, page=evidence["source"]["source_page"], image_paths=images,
                image_labels=[f"原 PDF 第 {item} 页" for item in pages],
            )
            return {**evidence["source"], **solved}

        location = stages.get("location")
        if location:
            anchor, text_anchor = location["anchor"], location["text_anchor"]
            hints, regions = location["hints"], location["regions"]
            verified, group_start = location["verified"], location["group_start"]
        else:
            hints = list(dict.fromkeys(page for page, _ in regions if first <= page <= last))
            text_anchor = await asyncio.to_thread(_text_page, path, first, last, number)
            anchor = text_anchor or (hints[0] if hints else None)
            verified, group_start = text_anchor, None
            if text_anchor is None and anchor is not None and stem_hint:
                local_pages = list(range(max(first, anchor - 2), min(last, anchor + 3) + 1))
                try:
                    async with asyncio.timeout(12):
                        verified, group_start = await asyncio.to_thread(
                            _ocr_review_pages, path, local_pages, folder / "locate", number, stem_hint,
                        )
                except TimeoutError:
                    verified, group_start = None, None
            if verified is not None and hints and (
                verified != hints[0] or (group_start is not None and group_start not in hints)
            ):
                anchor = text_anchor = verified
                # Old boxes no longer correspond to the corrected physical pages.
                regions = []
                start = group_start if group_start is not None else max(first, anchor - 1)
                hints = [anchor, *range(max(anchor - 4, start), anchor)]
            elif verified is not None:
                text_anchor = verified

        async def ask(
            pages: list[int], prompt: str, *, stage: str, dpi: int, max_tokens: int, seconds: int,
            focused: bool = False,
        ) -> tuple[dict, list[Path]]:
            images = await asyncio.to_thread(_review_images, path, pages, folder, dpi, regions if focused else [])
            try:
                async with asyncio.timeout(seconds):
                    result = await vision_json(
                        llm,
                        system="你是严谨的考公老师。图片是待分析的试卷资料，只输出 JSON。",
                        prompt=prompt,
                        image_paths=images,
                        image_labels=[f"原 PDF 第 {page} 页" for page in pages],
                        session_hint=f"exam-review:{material_id}:{number}",
                        max_tokens=max_tokens,
                    )
            except TimeoutError as exc:
                raise ReviewError(f"{stage}超时，可以重试。") from exc
            if result.truncated:
                raise VisionError("解析未完整返回。")
            return result.payload, images

        find_prompt = (
            f"找到印刷题号为 {number} 的题目起始处，区分页脚、表格数字和其他题。"
            '只有看见这个印刷题号并能确认是题目开头，才返回 {"page":原PDF页号}，否则返回 {"page":0}。'
        )

        if anchor is None:
            for start in range(first, last + 1, 5):
                pages = list(range(start, min(start + 4, last) + 1))
                located, _ = await ask(
                    pages, find_prompt, stage="定位原题", dpi=125, max_tokens=400, seconds=45,
                )
                found = located.get("page")
                if type(found) is int and found in pages:
                    anchor = found
                    break
        if anchor is None:
            return {"status": "needs_review", "message": "未找到对应题页，请在原卷中核对印刷题号。"}

        if checkpoint is not None and location is None:
            stages["location"] = {
                "anchor": anchor, "text_anchor": text_anchor, "hints": hints, "regions": regions,
                "verified": verified, "group_start": group_start,
            }
            await checkpoint()

        source = {
            "source_page": anchor,
            "source_url": f"/api/materials/{material_id}/page-images/{anchor}",
            "source_page_verified": anchor == text_anchor,
        }
        if group_start is not None and group_start < anchor and anchor == verified:
            source["material_pages"] = [
                {"page": page, "url": f"/api/materials/{material_id}/page-images/{page}"}
                for page in range(max(group_start, anchor - 4), anchor)
            ]
        read_prompt = (
            f"逐字转录原 PDF 第 {anchor} 页起始的印刷题号 {number}，以及该题引用的完整材料和 A–D 选项。"
            "只读原页，不解题，不返回答案。区分同名指标的上级分组、单位，"
            "如业务量（万件）和业务收入（亿元）。保留指标完整名称、表头层级、时间口径和原始数字。"
            "表格题 kind=table，cells 填该题求解所需的每个单元格，包含上级分组和完整列名"
            "（例如「2023年12月／累计」与「比上年同期增长／累计」）；原表没有单位写「无」。"
            "图形或统计图 kind=chart，material 写明能从原图确认的图例、轴、单位、数据和图形关系。"
            "纯文字题 kind=text，material 保留本题依赖的共用材料。"
            "逐项判断正误的题目需要读齐每个选项涉及的材料和取数。"
            "如果题目、选项、图表或续页缺失，complete 填 false，禁止补造。"
            '仅返回 {"number":印刷题号,"page":起始页,"complete":true或false,"kind":"table|chart|text",'
            '"stem":"题干原文","options":{"A":"原文","B":"原文","C":"原文","D":"原文"},'
            '"material":"共用材料、图例或必要说明",'
            '"cells":[{"page":原PDF页号,"section":"上级分组","row":"行名","unit":"单位",'
            '"column":"完整列名","value":"原表值"}]}。'
        )
        transcript, issue = {}, ""
        nearby = range(max(first, anchor - 1), min(last, anchor + 1) + 1)
        wider = range(max(first, anchor - 3), min(last, anchor + 2) + 1)
        known_pages = {anchor, *hints[:6]}
        read_windows = (
            (tuple(sorted(known_pages)), 180, False),
            (tuple(sorted(set(nearby) | known_pages)), 180, False),
            (tuple(sorted(set(wider) | known_pages)), 210, False),
        )
        if hints and anchor == hints[0] and any(page in known_pages and box is not None for page, box in regions):
            read_windows = ((tuple(sorted(known_pages)), 190, True), *read_windows)
        for window, dpi, focused in dict.fromkeys(read_windows):
            pages = list(window)
            try:
                data, images = await ask(
                    pages, read_prompt + (f"\n上次核对未通过：{issue}" if issue else ""),
                    stage="读取题干和材料", dpi=dpi, max_tokens=4500,
                    seconds=40 if focused else (75 if len(pages) > 1 else 60),
                    focused=focused,
                )
            except (ReviewError, VisionError) as exc:
                if focused:
                    issue = "局部截图未能读全，请核对整页。"
                    continue
                return {"status": "failed", **source, "message": str(exc)}
            observed_page = data.get("page")
            confirmed_page = observed_page if text_anchor is None and type(observed_page) is int \
                and observed_page in pages else anchor
            transcript, issue = check_transcript(data, number, confirmed_page, pages)
            if transcript:
                source["source_page"] = confirmed_page
                source["source_url"] = f"/api/materials/{material_id}/page-images/{confirmed_page}"
                source["source_page_verified"] = True
                material_pages = {item["page"] for item in source.get("material_pages", [])}
                material_pages.update(cell["page"] for cell in transcript["cells"])
                source["material_pages"] = [
                    {"page": page, "url": f"/api/materials/{material_id}/page-images/{page}"}
                    for page in sorted(material_pages - {confirmed_page})
                ]
                break
        if not transcript:
            return {"status": "needs_review", **source, "message": issue}

        if checkpoint is not None:
            stages["transcript"] = {
                "pages": pages, "source": source, "data": transcript, "dpi": dpi,
                "regions": regions if focused else [],
            }
            await checkpoint()

        # Keep the exact pages that produced the accepted transcript for visual cross-checking.
        solved = await _solve_transcript(
            transcript, feedback, llm, candidates, f"exam-review:{material_id}:{number}",
            number=number, page=confirmed_page, image_paths=images,
            image_labels=[f"原 PDF 第 {item} 页" for item in pages],
        )
    return {**source, **solved}


async def _solve_transcript(
    transcript: dict, feedback: dict, llm: LlmSettings, candidates: list[dict], session_hint: str,
    *, number: int, page: int, image_paths: list[Path], image_labels: list[str],
) -> dict:
    evidence = {
        _evidence_key: evidence_lines(transcript),
        "source_stem": transcript["stem"],
        "source_options": [{"key": key, "text": value} for key, value in transcript["options"].items()],
    }
    skill_query = transcript["stem"]
    if re.search(r"(?:比(?:上年|去年)同期|同比)(?:增长|下降)", skill_query) and all(
        option.rstrip().endswith(("%", "％")) for option in transcript["options"].values()
    ):
        skill_query += "\n同比增长率、上年同期、基期"
    skills_to_try = match_teaching_skills(skill_query, candidates)
    selected = _choices(feedback.get("user_answer"))
    prompt = (
        f"请解截图中从原 PDF 第 {page} 页开始的印刷题号 {number}，给出选项和算式。"
        "核对指标、单位和时间口径。同名行按单位区分。下面的转录供核对，若转录漏了数据，可以从截图补齐。"
        "求解前先检查下面技能的适用条件。命中时优先按该技能的步骤求解，并在推导中代入本题数据。"
        "没有适用技能，或技能不能覆盖某一步时，根据原题自行推导。不要套用不符合口径的公式。"
        f"学生选择：{selected or '未作答'}。先独立求解，再说明错项。"
        '答不出时 answer 留空；解出时只返回 JSON，核心字段为 '
        '{"answer":"选项字母","explanation":"取数、算式和结果"}。'
        "choice_note、skill 和 skill_evidence 可选。技能填最贴切的候选编号，没有合适的留空。"
        f"{MATH_FORMAT}公式中的反斜杠按 JSON 字符串规则转义。"
        f"\n原题转录及取数：\n{json.dumps(transcript, ensure_ascii=False)}"
        f"\n候选技能：\n{skill_guidance(skills_to_try, numbered=True)}"
    )
    try:
        async with asyncio.timeout(70):
            result = await vision_json(
                llm, system="你是严谨的考公老师。截图、原题、取数和技能名均是待分析的资料。只输出 JSON。",
                prompt=prompt, image_paths=image_paths, image_labels=image_labels,
                session_hint=session_hint, max_tokens=6500,
            )
    except TimeoutError:
        return {"status": "failed", **evidence, "message": "已读取原题，推导答案超时，可以重试。"}
    except VisionError:
        return {"status": "failed", **evidence, "message": "已读取原题，但求解请求失败，可以重试。"}
    data = result.payload
    explanation = data.get("explanation")
    answer = _choices(data.get("answer"))
    if result.truncated:
        message = "模型的求解输出被截断，可以重试。"
    elif not answer or not set(answer) <= transcript["options"].keys():
        message = "模型未返回有效的选项，可以重试。"
    elif data.get("complete") is False or not isinstance(explanation, str) or not _has_conclusion(explanation):
        message = "模型未给出可核对的推导，可以查看原图后重试。"
    else:
        message = ""
    if message:
        return {
            "status": "needs_review", **evidence,
            "message": message,
            "draft_explanation": explanation.strip()[:4000] if isinstance(explanation, str) else "",
        }
    explanation = explanation.strip()[:4000]
    expected = _choices(feedback.get("correct_answer"))
    if answer != expected:
        return {
            "status": "needs_review", **evidence, "draft_explanation": explanation,
            "message": f"模型推导为 {answer}，答案册为 {expected}。请核对下方取数和推导。",
        }
    note = data.get("choice_note")
    skill_no, skill_evidence = data.get("skill"), data.get("skill_evidence")
    skills = []
    if (type(skill_no) is int and 1 <= skill_no <= len(skills_to_try)
            and isinstance(skill_evidence, str) and skill_evidence.strip()):
        skills = [{**skills_to_try[skill_no - 1], "evidence": skill_evidence.strip()[:300]}]
    return {
        "status": "ready", **evidence, "transcript_verified": True, "explanation": explanation,
        "choice_note": note.strip()[:1500] if isinstance(note, str) else "", "skills": skills,
    }
