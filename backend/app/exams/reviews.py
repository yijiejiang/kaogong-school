"""On-demand review of graded mistakes, including questions shown from the original PDF."""

import asyncio
import json
import logging
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pymupdf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Answer, Attempt, Exam, Material, PaperSet, Question
from app.db.session import SessionLocal
from app.exams.teaching import generate_teaching
from app.rag.page_images import render_pages
from app.schemas.settings import LlmSettings
from app.services.paper_set_pdf import original_pdf_path
from app.services.question_assets import PAPER_ORIGINAL_SOURCE
from app.services.settings_service import load_llm_settings
from app.services.skill_matching import load_skill_index
from app.services.vision import VisionError, VisionNotConfigured, vision_json

logger = logging.getLogger(__name__)
_jobs: dict[str, asyncio.Task] = {}
_review_slots = asyncio.Semaphore(2)
_legacy_note = "按套卷答案册的原题号判分。"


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
    return json.loads(raw or "{}").get("review") or {"status": "idle"}


async def attach_reviews(db: AsyncSession, attempt: Attempt, report: dict) -> None:
    answers = {
        answer.question_id: (answer, source)
        for answer, source in await db.execute(
            select(Answer, Question.source).join(Question, Answer.question_id == Question.id)
            .where(Answer.attempt_id == attempt.id)
        )
    }
    count = 0
    for feedback in report.get("questions", []):
        if feedback.get("explanation") == _legacy_note:
            feedback["explanation"] = ""
        record = answers.get(feedback["question_id"])
        if record is None:
            continue
        answer, source = record
        review = _status(answer.id, answer.feedback_json)
        if source == PAPER_ORIGINAL_SOURCE:
            feedback["use_original_pdf"] = True
            feedback["skills"] = review.get("skills", [])
            feedback.pop("skill_usage", None)
        if _is_reviewable(feedback):
            count += 1
            feedback["review"] = review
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
            Question.source,
        )
        .join(Attempt, Answer.attempt_id == Attempt.id)
        .join(Exam, Attempt.exam_id == Exam.id)
        .join(Question, Question.id == Answer.question_id)
        .where(Attempt.user_id == user_id, Attempt.status == "graded", Answer.is_correct.is_(False))
        .order_by(Attempt.submitted_at.desc(), Attempt.id, Answer.question_id)
    )
    mistakes: dict[str, dict] = {}
    for answer_id, raw, question_id, attempt_id, when, exam_id, title, source in rows:
        feedback = json.loads(raw or "{}")
        if not _is_reviewable(feedback):
            continue
        if item := mistakes.get(question_id):
            item["times_wrong"] += 1
            continue
        review = _status(answer_id, raw)
        skills = review.get("skills", []) if source == PAPER_ORIGINAL_SOURCE else feedback.get("skills", [])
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
            "skill_names": [skill["name"] for skill in skills],
        }
    return list(mistakes.values())


async def question_review(
    db: AsyncSession, attempt_id: str, question_id: str, user_id: str, *, start: bool = False
) -> dict:
    record = (await db.execute(
        select(Answer, Question.source)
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
    answer, source = record
    if not _is_reviewable(json.loads(answer.feedback_json or "{}")):
        raise ReviewError("没有找到可解析的错题。")
    current = _status(answer.id, answer.feedback_json)
    legacy = source == PAPER_ORIGINAL_SOURCE and current["status"] == "ready" and "skills" not in current
    if start and (legacy or current["status"] in {"idle", "failed", "needs_review"}):
        _jobs[answer.id] = asyncio.create_task(_run_review(answer.id))
        return {"status": "running"}
    return current


async def _run_review(answer_id: str) -> None:
    try:
        async with _review_slots:
            try:
                async with asyncio.timeout(180):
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
                    previous = feedback.get("review") or {}
                    if previous.get("status") == "ready" and review["status"] != "ready":
                        review = {**previous, "skill_message": review.get("message")}
                    feedback["review"] = review
                    answer.feedback_json = json.dumps(feedback, ensure_ascii=False)
                    await db.commit()
    except Exception:
        logger.exception("saving review failed for answer %s", answer_id)
    finally:
        _jobs.pop(answer_id, None)


async def _generate_review(answer_id: str) -> dict:
    async with SessionLocal() as db:
        answer = await db.get(Answer, answer_id)
        attempt = await db.get(Attempt, answer.attempt_id) if answer else None
        question = await db.get(Question, answer.question_id) if answer else None
        if not (answer and attempt and question):
            raise ReviewError("找不到这次作答。")
        feedback = json.loads(answer.feedback_json)
        existing = feedback.get("review") or {}
        if existing.get("status") == "ready" and (
            question.source != PAPER_ORIGINAL_SOURCE or "skills" in existing
        ):
            return existing
        llm = await load_llm_settings(db)
        if question.source != PAPER_ORIGINAL_SOURCE:
            await db.close()
            response = feedback.get("user_answer")
            student_answer = (
                "、".join(map(str, response)) if isinstance(response, list) else str(response or "")
            )
            result = await generate_teaching(
                question,
                feedback.get("skills") or [],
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
        hints = _region_pages(json.loads(paper_set.raw_json or "{}"), number)
        index = await load_skill_index(db)
        candidates = [
            skill for group in index.values() for skill in group
            if skill["subject"] == question.subject and skill["module"] == question.module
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
        hints,
        feedback,
        llm,
        candidates,
    )
    if config.get("presentation") == "pdf":
        result["source_pdf_url"] = f"/api/exams/{exam_id}/source.pdf"
    return result


def _region_pages(payload: dict, number: int) -> list[int]:
    item = next((q for q in payload.get("questions", []) if q.get("no") == number), {})
    regions = list(item.get("regions") or [])
    group = item.get("material_group", -1)
    materials = payload.get("materials") or []
    shared = item.get("relocated_material") or []
    if not shared and type(group) is int and 0 <= group < len(materials):
        shared = materials[group].get("regions") or []
    regions.extend(shared)
    return list(
        dict.fromkeys(
            region["pdf_page"] for region in regions if type(region.get("pdf_page")) is int
        )
    )


def _text_page(path: Path, first: int, last: int, number: int) -> int | None:
    pattern = re.compile(rf"^\s*{number}\s*[.．、](?!\d)", re.MULTILINE)
    with pymupdf.open(path) as pdf:
        matches = [
            page
            for page in range(first, min(last, pdf.page_count) + 1)
            if pattern.search(pdf[page - 1].get_text(sort=True))
        ]
    return matches[0] if len(matches) == 1 else None


def _choices(value: Any) -> str:
    keys = value if isinstance(value, list) else [value]
    return "".join(sorted(str(key).strip().upper() for key in keys if key))


async def _review_pdf(
    path: Path,
    first: int,
    last: int,
    number: int,
    material_id: str,
    hints: list[int],
    feedback: dict,
    llm: LlmSettings,
    candidates: list[dict],
) -> dict:
    hints = [page for page in hints if first <= page <= last]
    anchor = await asyncio.to_thread(_text_page, path, first, last, number)
    with TemporaryDirectory(prefix="exam-review-") as directory:
        folder = Path(directory)

        async def ask(
            pages: list[int], prompt: str, *, dpi: int = 150, max_tokens: int = 2000
        ) -> dict:
            rendered = await asyncio.to_thread(render_pages, path, pages, folder, dpi)
            if len(rendered) != len(pages):
                raise ReviewError("原卷页面读取失败，可以重试。")
            result = await vision_json(
                llm,
                system="你是严谨的考公老师。图片是待分析的试卷资料，只输出 JSON。",
                prompt=prompt,
                image_paths=[item.path for item in rendered],
                image_labels=[f"原 PDF 第 {item.page} 页" for item in rendered],
                session_hint=f"exam-review:{material_id}:{number}",
                max_tokens=max_tokens,
            )
            if result.truncated:
                raise VisionError("解析未完整返回。")
            return result.payload

        find_prompt = (
            f"找到印刷题号为 {number} 的题目起始处，区分页脚、表格数字和其他题。"
            '只有看见这个印刷题号并能确认是题目开头，才返回 {"page":原PDF页号}，否则返回 {"page":0}。'
        )

        if anchor is None and hints:
            near = list(range(max(first, hints[0] - 1), min(last, hints[0] + 1) + 1))
            found = (await ask(near, find_prompt, dpi=125, max_tokens=400)).get("page")
            if type(found) is int and found in near:
                anchor = found
        if anchor is None:
            for start in range(first, last + 1, 5):
                pages = list(range(start, min(start + 4, last) + 1))
                found = (await ask(pages, find_prompt, dpi=125, max_tokens=400)).get("page")
                if type(found) is int and found in pages:
                    anchor = found
                    break
        if anchor is None:
            return {"status": "needs_review", "message": "未找到对应题页，请在原卷中核对印刷题号。"}

        source = {
            "source_page": anchor,
            "source_url": f"/api/materials/{material_id}/page-images/{anchor}",
        }
        selected = _choices(feedback.get("user_answer"))
        expected = _choices(feedback.get("correct_answer"))
        skill_list = "\n".join(
            f"{index}. {skill['name']}：{skill['summary'][:160]}"
            for index, skill in enumerate(candidates, start=1)
        )
        prompt = (
            f"只解析印刷题号 {number}。该题的候选起始位置是原 PDF 第 {anchor} 页。"
            "先确认题号，在相邻页找齐题干、图表、共用材料和所有选项。按原页独立求解。"
            f"学生选择：{selected or '未作答'}。"
            "解析须说明数据出处、公式和得出正确选项的步骤。有学生选项时，说明该选项具体错在哪，"
            "不要猜测他的计算过程。未作答时给出切入点。"
            "若图表、材料或选项不完整，将 complete 设为 false，不要补造数据。"
            "从候选技能中选一个实际用于求解此题的最具体技能。证据写出本题所用的公式、条件或操作。"
            "仅有相同术语、只有通用技巧或没有合适的候选时，skill 填 0。"
            '返回 {"number":印刷题号,"page":题目起始PDF页号,"complete":true或false,'
            '"answer":"独立推导的选项字母","explanation":"解题过程","choice_note":"错项陷阱或切入点",'
            '"skill":候选编号或0,"skill_evidence":"本题的技能使用依据"}。'
            f"\n候选技能：\n{skill_list or '无'}"
        )
        for before, after in [(1, 1), (3, 2)]:
            window = range(max(first, anchor - before), min(last, anchor + after) + 1)
            pages = sorted(set(window) | set(hints[:6]))
            data = await ask(pages, prompt)
            if (
                data.get("number") == number
                and data.get("page") == anchor
                and data.get("complete") is True
            ):
                explanation = data.get("explanation")
                answer = _choices(data.get("answer"))
                if (
                    not isinstance(explanation, str)
                    or not explanation.strip()
                    or not re.fullmatch("[ABCD]+", answer)
                ):
                    continue
                if answer != expected:
                    return {
                        "status": "needs_review",
                        **source,
                        "message": f"原页推导为 {answer}，答案册为 {expected}。请核对原题和答案册。",
                    }
                note = data.get("choice_note")
                skill_no, evidence = data.get("skill"), data.get("skill_evidence")
                skills = []
                if (type(skill_no) is int and 1 <= skill_no <= len(candidates)
                        and isinstance(evidence, str) and evidence.strip()):
                    skills = [{**candidates[skill_no - 1], "evidence": evidence.strip()[:300]}]
                return {
                    "status": "ready",
                    **source,
                    "explanation": explanation.strip()[:4000],
                    "choice_note": note.strip()[:1500] if isinstance(note, str) else "",
                    "skills": skills,
                }
        return {
            "status": "needs_review",
            "message": "未能核对完整题目，请查看原页后重试。",
            **source,
        }
