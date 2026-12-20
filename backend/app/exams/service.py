"""Exam generation, attempt lifecycle, and report retrieval."""

import asyncio
import json
import logging
import random
import re
import uuid
from datetime import UTC, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Answer,
    Attempt,
    Exam,
    ExamQuestion,
    KnowledgePoint,
    Material,
    PaperSet,
    Question,
    utcnow,
)
from app.exams.ai_generator import AiGenerationError, generate_ai_questions
from app.exams.clock import timer_state
from app.exams.grading import grade_attempt
from app.schemas.settings import LlmSettings
from app.services.answer_key import load_set_answers, normalize_answer_letters
from app.services.llm import role_model_config
from app.services.paper_set_pdf import original_pdf_path
from app.services.paper_set_verification import verified_question_ids
from app.services.question_assets import PAPER_ORIGINAL_SOURCE, material_images
from app.services.question_context import (
    context_payload,
    load_question_contexts,
    question_context_gap,
)
from app.services.question_identity import (
    question_has_visuals,
    text_fingerprint,
)
from app.services.question_validation import check_question
from app.services.retry import error_text, is_retryable_error
from app.services.skill_matching import load_skill_index, match_question_skills
from app.services.usage import record_service_usage, record_usage

logger = logging.getLogger(__name__)

# 交卷批改保留最近一次结果即可安全重试，因此存储终态前可以整体回滚。
GRADING_RETRY_DELAYS: tuple[float, ...] = (2.0, 6.0)
GRADING_ATTEMPTS_PER_RUN = len(GRADING_RETRY_DELAYS) + 1
GRADING_AUTO_RETRY_DELAYS: tuple[float, ...] = (15.0, 45.0, 120.0)
MAX_GRADING_ATTEMPTS = (
    len(GRADING_AUTO_RETRY_DELAYS) + 1
) * GRADING_ATTEMPTS_PER_RUN
GRADING_RECOVERY_INTERVAL = 15.0

# 后台批改任务，防止被 GC 回收；按 attempt_id 去重。
_grading_tasks: dict[str, asyncio.Task] = {}


def _grading_active(attempt_id: str) -> bool:
    task = _grading_tasks.get(attempt_id)
    return task is not None and not task.done()


def _schedule_grading_task(attempt_id: str, coro) -> bool:
    existing = _grading_tasks.get(attempt_id)
    if existing is not None and not existing.done():
        coro.close()
        return False
    task = asyncio.create_task(coro)

    def _cleanup(done: asyncio.Task) -> None:
        if _grading_tasks.get(attempt_id) is done:
            _grading_tasks.pop(attempt_id, None)
        if not done.cancelled():
            exc = done.exception()
            if exc is not None:
                logger.error(
                    "grading task crashed: %s", attempt_id, exc_info=exc
                )

    _grading_tasks[attempt_id] = task
    task.add_done_callback(_cleanup)
    return True


def _grading_auto_retry_delay(attempts: int) -> float | None:
    if not GRADING_AUTO_RETRY_DELAYS:
        return None
    index = max(0, (attempts - 1) // GRADING_ATTEMPTS_PER_RUN)
    if index >= len(GRADING_AUTO_RETRY_DELAYS):
        return None
    return GRADING_AUTO_RETRY_DELAYS[index]


class ExamError(RuntimeError):
    pass


TAG_ALIASES = {
    "图推": "图形推理",
    "图形": "图形推理",
    "资分": "资料分析",
    "资料": "资料分析",
    "言语": "言语理解与表达",
    "数量": "数量关系",
    "判断": "判断推理",
    "常识": "常识判断",
    "逻辑": "逻辑判断",
    "类比": "类比推理",
    "定义": "定义判断",
}

MODULE_ALIASES = {
    "图推": "判断推理",
    "图形推理": "判断推理",
    "资分": "资料分析",
    "资料": "资料分析",
    "言语": "言语理解与表达",
    "数量": "数量关系",
    "常识": "常识判断",
}


def _canonical_tags(tags: list[str] | None) -> list[str]:
    result: list[str] = []
    for tag in tags or []:
        value = str(tag).strip()
        if not value:
            continue
        value = TAG_ALIASES.get(value, value)
        if value not in result:
            result.append(value)
    return result


def _apply_difficulty(statement, difficulty: str):
    if difficulty == "easy":
        return statement.where(Question.difficulty <= 2)
    if difficulty == "hard":
        return statement.where(Question.difficulty >= 4)
    if difficulty == "medium":
        return statement.where(Question.difficulty.between(2, 4))
    return statement


def _aware(value):
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def generate_exam(
    db: AsyncSession,
    subject: str,
    module: str,
    question_count: int,
    duration_minutes: int,
    difficulty: str,
    *,
    ai_count: int = 0,
    llm: LlmSettings | None = None,
    user_id: str = "local-user",
    tags: list[str] | None = None,
    exam_id: str | None = None,
) -> Exam:
    question_count = max(1, min(60, question_count))
    duration_minutes = max(5, min(180, duration_minutes))
    raw_module = (module or "").strip()
    module = MODULE_ALIASES.get(raw_module, raw_module)
    if raw_module in {"图推", "图形推理"} and not tags:
        tags = ["图形推理"]
    ai_count = max(0, min(ai_count, 30, question_count))
    tag_filters = _canonical_tags(tags)

    ai_questions: list[Question] = []
    ai_warning = ""
    if ai_count:
        if llm is None:
            ai_warning = "未配置 LLM，AI 网上选题已回退到题库。"
        else:
            kp_rows = list(
                (
                    await db.execute(
                        select(KnowledgePoint).where(
                            KnowledgePoint.module == module,
                            KnowledgePoint.level >= 2,
                        )
                    )
                ).scalars()
            )
            kp_options = [
                {"id": row.id, "name": row.name} for row in kp_rows
            ]
            if tag_filters:
                focused = [
                    item
                    for item in kp_options
                    if any(
                        tag in item["name"] or item["name"] in tag
                        for tag in tag_filters
                    )
                ]
                if focused:
                    kp_options = focused
            try:
                result = await generate_ai_questions(
                    llm,
                    subject=subject,
                    module=module,
                    count=ai_count,
                    difficulty=difficulty,
                    kp_options=kp_options,
                    tags=tag_filters,
                )
                for item in result.questions:
                    question = Question(**item)
                    db.add(question)
                    ai_questions.append(question)
                if result.prompt_tokens or result.completion_tokens:
                    await record_usage(
                        db,
                        user_id=user_id,
                        session_id="",
                        role="web_exam",
                        model=result.model,
                        prompt_tokens=result.prompt_tokens,
                        completion_tokens=result.completion_tokens,
                        llm=llm,
                        api_base=role_model_config(llm, "web_exam").api_base,
                    )
                if result.sources:
                    await record_service_usage(
                        db,
                        user_id=user_id,
                        service="search",
                        provider="deepseek",
                        units=1,
                        llm=llm,
                        note="出卷时联网搜集题目",
                    )
                await db.commit()
            except AiGenerationError as exc:
                await db.rollback()
                ai_warning = f"AI 网上选题失败：{exc}"
            except Exception as exc:  # noqa: BLE001 - provider errors vary
                await db.rollback()
                ai_warning = f"AI 网上选题失败：{str(exc)[:160]}"

    # 准入条件：必须是已通过的题，且答案不为空。
    # 空答案的题判不了分，进了试卷只会白送分或污染掌握度。
    base_statement = select(Question).where(
        Question.subject == subject,
        Question.module == module,
        Question.paper_set_id == "",
        Question.quality_status == "approved",
        Question.type.in_(["single", "multiple", "short"]),
        Question.answer_json.notin_(["{}", "", "null"]),
    )
    if tag_filters:
        # 连同 JSON 引号比较，防止短标签匹配到另一个长标签。
        for tag in tag_filters:
            base_statement = base_statement.where(
                Question.tags_json.contains(json.dumps(tag, ensure_ascii=False), autoescape=True)
            )

    def eligible(question: Question) -> bool:
        valid, _ = check_question(
            qtype=question.type, stem=question.stem, options_json=question.options_json,
            answer_json=question.answer_json, rubric_json=question.rubric_json,
        )
        if not valid:
            return False
        return not question_context_gap(question)

    questions = [q for q in await db.scalars(_apply_difficulty(base_statement, difficulty)) if eligible(q)]
    if len(questions) < question_count:
        questions = [q for q in await db.scalars(base_statement) if eligible(q)]
    ai_questions = [question for question in ai_questions if eligible(question)]
    if not questions and not ai_questions:
        # 不能拿其他模块的题凑数：学生要图推，给一套资料分析只会误导。
        if tag_filters:
            label = "、".join(tag_filters)
            message = (
                f"题库里没有「{module} · {label}」的题目。"
                "如果这份资料只提取了讲义、没有识别出题目，可以换一份带题目的资料，"
                "或者让我从网上搜题。"
            )
        else:
            message = (
                f"题库里还没有「{module}」的题目。"
                "可以换一份带题目的资料，或者让我从网上搜题。"
            )
        if ai_warning:
            message = f"{message}（{ai_warning}）"
        raise ExamError(message)

    recent = (
        select(Attempt.exam_id).join(Exam, Attempt.exam_id == Exam.id)
        .where(Attempt.user_id == user_id, Exam.module == module, Exam.subject == subject)
        .order_by(Attempt.created_at.desc()).limit(3)
    )
    seen_recent = set(await db.scalars(
        select(ExamQuestion.question_id).where(ExamQuestion.exam_id.in_(recent))
    ))
    rng = random.Random()
    rng.shuffle(questions)
    questions.sort(key=lambda q: (q.id in seen_recent, q.source == "seed"))
    signatures = {
        text_fingerprint(q.stem, q.options_json) for q in ai_questions if not question_has_visuals(q)
    }
    ai_ids = {q.id for q in ai_questions}
    distinct = []
    for q in questions:
        if q.id in ai_ids:
            continue
        if not question_has_visuals(q):
            key = text_fingerprint(q.stem, q.options_json)
            if q.context_id:
                key = f"{key}:{q.context_id}"
            if key in signatures:
                continue
            signatures.add(key)
        distinct.append(q)
    objective = [q for q in distinct if q.type in {"single", "multiple"}]
    short = [q for q in distinct if q.type == "short"]
    remaining = max(0, question_count - len(ai_questions))
    short_count = 0
    if not objective and short:
        short_count = min(remaining, len(short))
    elif short and remaining >= 10:
        short_count = min(2, len(short))
    elif short and remaining >= 4:
        short_count = 1

    objective_count = max(0, remaining - short_count)
    selected: list[Question] = ai_questions[:ai_count]
    selected.extend(objective[:objective_count])
    selected.extend(short[:short_count])
    if len(selected) < question_count:
        chosen_ids = {question.id for question in selected}
        for question in [*objective, *short]:
            if question.id in chosen_ids:
                continue
            selected.append(question)
            chosen_ids.add(question.id)
            if len(selected) >= question_count:
                break
    selected = selected[:question_count]
    rng.shuffle(selected)
    if not selected:
        raise ExamError("题库还没有可用题目。")

    warning_parts: list[str] = []
    if ai_warning:
        warning_parts.append(ai_warning)
    seed_count = sum(question.source == "seed" for question in selected)
    if seed_count:
        warning_parts.append(f"本卷含 {seed_count} 道内置练习题。")
    if len(selected) < question_count:
        warning_parts.append(
            f"符合条件的题目不足，实际组了 {len(selected)} 道。"
        )
    preparation_warning = "；".join(warning_parts)

    skill_index = await load_skill_index(db)
    for question in selected:
        matches = match_question_skills(question, skill_index, 1)
        if matches:
            question.skill_id = matches[0]["id"]
            question.skill_name = matches[0]["name"]
        elif question.skill_id:
            question.skill_id = ""
            question.skill_name = ""
    await db.flush()

    exam = Exam(
        id=exam_id or uuid.uuid4().hex,
        title=f"{module} · {len(selected)} 题 · {duration_minutes} 分钟",
        subject=subject,
        module=module,
        question_count=len(selected),
        duration_minutes=duration_minutes,
        difficulty=difficulty,
        config_json=json.dumps(
            {
                "subject": subject,
                "module": module,
                "question_count": question_count,
                "duration_minutes": duration_minutes,
                "difficulty": difficulty,
                "ai_count": ai_count,
            },
            ensure_ascii=False,
        ),
        status="ready",
    )
    db.add(exam)
    total_score = 0.0
    for index, question in enumerate(selected):
        score = 8.0 if question.type == "short" else 3.0
        total_score += score
        db.add(
            ExamQuestion(
                id=uuid.uuid4().hex,
                exam_id=exam.id,
                question_id=question.id,
                order_index=index,
                score=score,
            )
        )
    exam.blueprint_json = json.dumps(
        {
            "single": sum(1 for q in selected if q.type == "single"),
            "multiple": sum(1 for q in selected if q.type == "multiple"),
            "short": sum(1 for q in selected if q.type == "short"),
            "ai_generated": sum(
                1 for q in selected if q.source in {"ai", "web"}
            ),
            "ai_warning": ai_warning,
            "warning": preparation_warning,
            "total_score": total_score,
        },
        ensure_ascii=False,
    )
    await db.commit()
    await db.refresh(exam)
    return exam


async def delete_exam(db: AsyncSession, exam_id: str) -> bool:
    exam = await db.get(Exam, exam_id)
    if exam is None:
        return False
    attempt_ids = list(
        (
            await db.execute(
                select(Attempt.id).where(Attempt.exam_id == exam_id)
            )
        ).scalars()
    )
    if attempt_ids:
        await db.execute(
            delete(Answer).where(Answer.attempt_id.in_(attempt_ids))
        )
    await db.execute(delete(Attempt).where(Attempt.exam_id == exam_id))
    await db.execute(
        delete(ExamQuestion).where(ExamQuestion.exam_id == exam_id)
    )
    sets = list(
        (
            await db.execute(select(PaperSet).where(PaperSet.exam_id == exam_id))
        ).scalars()
    )
    for paper_set in sets:
        paper_set.exam_id = ""
    await db.delete(exam)
    await db.commit()
    return True


async def generate_exam_from_set(
    db: AsyncSession,
    set_id: str,
    duration_minutes: int | None = None,
    *,
    presentation: str = "pdf",
) -> Exam:
    """按原题号和答案册组卷；旧的分题裁图模式仍可显式请求。"""
    paper_set = await db.get(PaperSet, set_id)
    if paper_set is None:
        raise ExamError("套卷不存在。")
    original_only = presentation == "pdf"
    candidates = []
    verified_ids: set[str] = set()
    answers = load_set_answers(paper_set.answer_json)
    if original_only:
        unresolved = sorted(
            int(number) for number in json.loads(paper_set.answer_issues_json or "{}")
            if int(number) not in answers
        )
        if unresolved:
            preview = "、".join(str(number) for number in unresolved[:12])
            raise ExamError(f"还有 {len(unresolved)} 道原题的答案待核对（题号 {preview}），请在资料库补齐后出卷。")
        if not any(
            number > 0 and answer and all(key in "ABCD" for key in answer)
            for number, answer in answers.items()
        ):
            raise ExamError("这套卷还没有可用答案。请在资料库匹配或录入答案册。")
        material = await db.get(Material, paper_set.material_id)
        if original_pdf_path(material) is None:
            raise ExamError("找不到套卷的原 PDF，请先检查题本文件。")
        if not 1 <= paper_set.start_page <= paper_set.end_page or (
            material.pdf_page_count and paper_set.end_page > material.pdf_page_count
        ):
            raise ExamError("套卷的 PDF 页范围无效，请先重新识别题本目录。")
    else:
        if paper_set.status not in {"ready", "partial"}:
            raise ExamError("套卷还没解析完成，请先解析。")
        verified = verified_question_ids(paper_set.raw_json)
        if verified is None:
            raise ExamError("这套卷的旧裁图尚未复核，请从考试中心重新解析。")
        verified_ids = verified
        candidates = list((await db.scalars(
            select(Question)
            .where(
                Question.paper_set_id == paper_set.id,
                Question.source != PAPER_ORIGINAL_SOURCE,
            )
            .order_by(Question.question_no, Question.id)
        )).all())
    questions: list[Question] = []
    seen_numbers: set[int] = set()
    seen_content: set[tuple[int, str, tuple[tuple[str, str], ...]]] = set()
    for question in sorted(
        candidates, key=lambda item: item.quality_status != "approved"
    ):
        if question.id not in verified_ids or question.quality_status != "approved" or question_context_gap(question):
            continue
        try:
            options = json.loads(question.options_json or "[]")
        except json.JSONDecodeError:
            continue
        if not isinstance(options, list) or any(
            not isinstance(option, dict)
            or not isinstance(option.get("text"), str)
            or not isinstance(option.get("key"), str)
            or not option["key"].strip()
            for option in options
        ):
            continue
        normalized_options = [
            (option["key"].strip().upper(), "".join(option["text"].split()))
            for option in options
        ]
        keys = [key for key, _ in normalized_options]
        if question.type != "short" and (len(keys) < 2 or len(set(keys)) != len(keys)):
            continue
        number = question.question_no
        stem = re.sub(r"^\s*\d{1,3}[.．、]\s*", "", question.stem)
        signature = (
            question.material_group,
            "".join(stem.split()),
            tuple(sorted(normalized_options)),
        )
        # 图形选项只有「见图」时，文本不足以区分两道题。
        comparable = bool(options) and all(
            value and value != "见图" for _, value in normalized_options
        )
        if (number and number in seen_numbers) or (comparable and signature in seen_content):
            continue
        if number:
            seen_numbers.add(number)
        if comparable:
            seen_content.add(signature)
        questions.append(question)
    fallback_count = 0
    if 1 <= paper_set.start_page <= paper_set.end_page:
        active_versions: dict[int, list[Question]] = {}
        for version in await db.scalars(select(Question).where(
            Question.paper_set_id == paper_set.id,
            Question.source == PAPER_ORIGINAL_SOURCE,
            Question.quality_status == "source_only",
        )):
            active_versions.setdefault(version.question_no, []).append(version)
        for number, answer in sorted(answers.items()):
            if (
                number <= 0 or number in seen_numbers or not answer
                or any(key not in "ABCD" for key in answer)
            ):
                continue
            keys = sorted(set(answer))
            # 答案版本不同就新建题目，已创建的试卷仍使用其原答案快照。
            question_id = uuid.uuid5(
                uuid.NAMESPACE_URL, f"paper-original:{paper_set.id}:{number}:{''.join(keys)}"
            ).hex
            question = await db.get(Question, question_id)
            if question is None:
                question = Question(
                    id=question_id,
                    type="multiple" if len(keys) > 1 else "single",
                    subject="行测",
                    module="资料分析",
                    stem=f"请在 PDF 原页中查看原题第 {number} 题，并按原题选项作答。",
                    options_json=json.dumps([{"key": key, "text": ""} for key in "ABCD"]),
                    answer_json=json.dumps({"value": keys if len(keys) > 1 else keys[0]}),
                    explanation="按套卷答案册的原题号判分。",
                    source=PAPER_ORIGINAL_SOURCE,
                    material_id=paper_set.material_id,
                    paper_set_id=paper_set.id,
                    question_no=number,
                    quality_status="source_only",
                )
                db.add(question)
            question.quality_status = "source_only"
            for version in active_versions.get(number, []):
                if version.id != question.id:
                    version.quality_status = "archived"
            questions.append(question)
            fallback_count += 1
    questions.sort(key=lambda item: (item.question_no, item.id))
    if not questions:
        raise ExamError(
            f"已有 {len(verified_ids)} 道题通过裁图复核，但没有符合组卷条件的题。"
            "请检查答案册是否匹配，以及选项和标准答案是否完整。"
        )

    existing = await db.get(Exam, paper_set.exam_id) if paper_set.exam_id else None
    if existing is not None:
        existing_ids = list(
            (await db.scalars(
                select(ExamQuestion.question_id)
                .where(ExamQuestion.exam_id == existing.id)
                .order_by(ExamQuestion.order_index)
            )).all()
        )
        old_config = json.loads(existing.config_json or "{}")
        if (
            existing_ids == [question.id for question in questions]
            and old_config.get("presentation", "hybrid") == presentation
            and (not original_only or (
                old_config.get("start_page") == paper_set.start_page
                and old_config.get("end_page") == paper_set.end_page
            ))
        ):
            if db.dirty:
                await db.commit()
            return existing

    duration = duration_minutes or (existing.duration_minutes if existing else None)
    duration = duration or paper_set.duration_minutes or 30
    duration = max(5, min(180, duration))
    exam = Exam(
        id=uuid.uuid4().hex,
        title=f"{paper_set.title} · {len(questions)} 题",
        subject="行测",
        module="资料分析",
        question_count=len(questions),
        duration_minutes=duration,
        difficulty="mixed",
        config_json=json.dumps(
            {
                "paper_set_id": paper_set.id,
                "material_id": paper_set.material_id,
                "duration_minutes": duration,
                "presentation": presentation,
                "start_page": paper_set.start_page,
                "end_page": paper_set.end_page,
            },
            ensure_ascii=False,
        ),
        status="ready",
        source="paper_set",
    )
    db.add(exam)
    total_score = 0.0
    for index, question in enumerate(questions):
        score = 8.0 if question.type == "short" else 3.0
        total_score += score
        db.add(
            ExamQuestion(
                id=uuid.uuid4().hex,
                exam_id=exam.id,
                question_id=question.id,
                order_index=index,
                score=score,
            )
        )
    warnings = []
    if original_only:
        warnings.append("原 PDF 作答，按答案册判分。")
    elif fallback_count:
        warnings.append(f"{fallback_count} 道题使用 PDF 原页作答，按答案册判分。")
    if paper_set.expected_count > len(questions):
        warnings.append(f"原卷 {paper_set.expected_count} 道，本次可作答 {len(questions)} 道。")
    exam.blueprint_json = json.dumps(
        {
            "single": sum(1 for q in questions if q.type == "single"),
            "multiple": sum(1 for q in questions if q.type == "multiple"),
            "short": sum(1 for q in questions if q.type == "short"),
            "ai_generated": 0,
            "warning": " ".join(warnings),
            "total_score": total_score,
        },
        ensure_ascii=False,
    )
    paper_set.exam_id = exam.id
    await db.commit()
    await db.refresh(exam)
    return exam


def exam_summary(exam: Exam) -> dict:
    try:
        blueprint = json.loads(exam.blueprint_json or "{}")
    except json.JSONDecodeError:
        blueprint = {}
    return {
        "id": exam.id,
        "title": exam.title,
        "subject": exam.subject,
        "module": exam.module,
        "question_count": exam.question_count,
        "duration_minutes": exam.duration_minutes,
        "difficulty": exam.difficulty,
        "ai_generated": int(blueprint.get("ai_generated") or 0),
        "warning": str(
            blueprint.get("warning") or blueprint.get("ai_warning") or ""
        ),
        "source": exam.source or "generated",
        "created_at": exam.created_at.isoformat(),
    }


async def list_exams(db: AsyncSession, limit: int = 20) -> list[dict]:
    result = await db.execute(select(Exam).order_by(Exam.created_at.desc()).limit(limit))
    return [exam_summary(exam) for exam in result.scalars()]


async def get_exam_take(db: AsyncSession, exam_id: str) -> dict:
    exam = await db.get(Exam, exam_id)
    if exam is None:
        raise ExamError("试卷不存在。")
    rows = (
        await db.execute(
            select(ExamQuestion, Question)
            .join(Question, ExamQuestion.question_id == Question.id)
            .where(ExamQuestion.exam_id == exam_id)
            .order_by(ExamQuestion.order_index)
        )
    ).all()
    contexts = await load_question_contexts(db, [question for _, question in rows])
    source_pdf = None
    suggested_pages = {}
    if exam.source == "paper_set" and any(
        question.source == PAPER_ORIGINAL_SOURCE for _, question in rows
    ):
        config = json.loads(exam.config_json or "{}")
        paper_set = await db.get(PaperSet, config.get("paper_set_id", ""))
        if paper_set:
            source_pdf = {
                "material_id": paper_set.material_id,
                "start_page": paper_set.start_page,
                "end_page": paper_set.end_page,
            }
            if config.get("presentation") == "pdf":
                source_pdf.update({
                    "start_page": config["start_page"],
                    "end_page": config["end_page"],
                    "pdf_url": f"/api/exams/{exam.id}/source.pdf",
                })
            payload = json.loads(paper_set.raw_json or "{}")
            for item in payload.get("questions", []):
                regions = item.get("regions", [])
                if regions:
                    page = regions[0].get("pdf_page")
                    if type(page) is int and paper_set.start_page <= page <= paper_set.end_page:
                        suggested_pages[item["no"]] = page
    return {
        **exam_summary(exam),
        "source_pdf": source_pdf,
        "questions": [
            {
                "id": question.id,
                "order_index": link.order_index,
                "type": question.type,
                "stem": question.stem,
                "options": json.loads(question.options_json or "[]"),
                "score": link.score,
                "knowledge_point_id": question.knowledge_point_id,
                "knowledge_point_name": question.knowledge_point_name,
                "image_url": (
                    f"/api/questions/{question.id}/image"
                    if question.image_path
                    else ""
                ),
                "material_images": material_images(question),
                **context_payload(question, contexts),
                "question_no": question.question_no,
                "use_original_pdf": question.source == PAPER_ORIGINAL_SOURCE,
                "suggested_pdf_page": suggested_pages.get(question.question_no),
            }
            for link, question in rows
        ],
    }


async def _load_answers(db: AsyncSession, attempt_id: str) -> dict[str, Any]:
    rows = (
        await db.execute(select(Answer).where(Answer.attempt_id == attempt_id))
    ).scalars()
    answers: dict[str, Any] = {}
    for row in rows:
        try:
            answers[row.question_id] = json.loads(row.response_json or "null")
        except json.JSONDecodeError:
            answers[row.question_id] = None
    return answers


async def start_attempt(db: AsyncSession, exam_id: str, user_id: str) -> dict:
    exam = await db.get(Exam, exam_id)
    if exam is None:
        raise ExamError("试卷不存在。")
    if (exam.source or "generated") == "paper":
        raise ExamError("这是纸卷批改生成的试卷，只能查看报告，不能重新作答。")
    if exam.source == "paper_set":
        config = json.loads(exam.config_json or "{}")
        paper_set = await db.get(PaperSet, config.get("paper_set_id", ""))
        verified_ids = verified_question_ids(paper_set.raw_json) if paper_set else None
        links = (await db.execute(
            select(Question.id, Question.source, Question.paper_set_id)
            .join(ExamQuestion, ExamQuestion.question_id == Question.id)
            .where(ExamQuestion.exam_id == exam_id)
        )).all()
        if paper_set is None or not links or any(
            set_id != paper_set.id
            or (source != PAPER_ORIGINAL_SOURCE and qid not in (verified_ids or ()))
            for qid, source, set_id in links
        ):
            raise ExamError("这份试卷含未复核的裁图，请在考试中心选原套题重新创建。")

    existing = (
        await db.execute(
            select(Attempt)
            .where(
                Attempt.exam_id == exam_id,
                Attempt.user_id == user_id,
                Attempt.status == "in_progress",
            )
            .order_by(Attempt.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if existing is None:
        total_score = sum(
            link.score
            for link in (
                await db.execute(
                    select(ExamQuestion).where(ExamQuestion.exam_id == exam_id)
                )
            ).scalars()
        )
        existing = Attempt(
            id=uuid.uuid4().hex,
            exam_id=exam_id,
            user_id=user_id,
            status="in_progress",
            started_at=utcnow(),
            total_score=total_score,
        )
        db.add(existing)
        try:
            await db.commit()
            await db.refresh(existing)
        except IntegrityError:
            # 并发打开同一份试卷时，唯一索引只允许一条 in_progress；
            # 输的一方回滚后复用赢家创建的作答记录。
            await db.rollback()
            existing = (
                await db.execute(
                    select(Attempt)
                    .where(
                        Attempt.exam_id == exam_id,
                        Attempt.user_id == user_id,
                        Attempt.status == "in_progress",
                    )
                    .order_by(Attempt.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if existing is None:
                raise ExamError("开始考试失败，请稍后重试。") from None

    return {
        "attempt_id": existing.id,
        "status": existing.status,
        "started_at": existing.started_at.isoformat(),
        **timer_state(existing, exam.duration_minutes, utcnow()),
        "exam": await get_exam_take(db, exam_id),
        "answers": await _load_answers(db, existing.id),
    }


async def set_attempt_timer(
    db: AsyncSession, attempt_id: str, user_id: str, paused: bool
) -> dict:
    for _ in range(4):
        row = (await db.execute(
            select(Attempt, Exam.duration_minutes)
            .join(Exam, Attempt.exam_id == Exam.id)
            .where(Attempt.id == attempt_id, Attempt.user_id == user_id)
        )).one_or_none()
        if row is None:
            raise ExamError("作答记录不存在。")
        attempt, duration = row
        if attempt.status != "in_progress":
            raise ExamError("交卷后不能调整计时。")
        now = utcnow()
        clock = timer_state(attempt, duration, now)
        if clock["timer_paused"] == paused or (paused and not clock["remaining_milliseconds"]):
            return clock

        paused_at = _aware(attempt.paused_at)
        paused_seconds = attempt.paused_seconds
        if paused_at is not None:
            paused_seconds += max(0.0, (now - paused_at).total_seconds())
        updated = await db.execute(
            update(Attempt)
            .where(
                Attempt.id == attempt_id,
                Attempt.status == "in_progress",
                Attempt.paused_at == attempt.paused_at,
                Attempt.paused_seconds == attempt.paused_seconds,
            )
            .values(paused_at=now if paused else None, paused_seconds=paused_seconds)
            .execution_options(synchronize_session=False)
            .returning(Attempt.id)
        )
        if updated.scalar_one_or_none() is not None:
            await db.commit()
            return {**clock, "timer_paused": paused}
        await db.rollback()
    raise ExamError("计时状态刚刚更新，请重试。")


async def save_answers(
    db: AsyncSession, attempt_id: str, answers: list[dict]
) -> int:
    attempt = await db.get(Attempt, attempt_id)
    if attempt is None:
        raise ExamError("作答记录不存在。")
    if attempt.status != "in_progress":
        raise ExamError("试卷已提交，不能继续作答。")

    links = (
        await db.execute(
            select(ExamQuestion).where(ExamQuestion.exam_id == attempt.exam_id)
        )
    ).scalars()
    max_scores = {link.question_id: link.score for link in links}

    await db.execute(delete(Answer).where(Answer.attempt_id == attempt_id))
    saved = 0
    for item in answers:
        question_id = str(item.get("question_id", ""))
        if question_id not in max_scores:
            continue
        db.add(
            Answer(
                id=uuid.uuid4().hex,
                attempt_id=attempt_id,
                question_id=question_id,
                response_json=json.dumps(item.get("response"), ensure_ascii=False),
                max_score=max_scores[question_id],
            )
        )
        saved += 1
    await db.commit()
    return saved


async def submit_attempt(
    db: AsyncSession, attempt_id: str, answers: list[dict]
) -> dict:
    """保存答案并将判分交给后台任务。讲解由报告页按题触发。"""
    attempt = await db.get(Attempt, attempt_id)
    if attempt is None:
        raise ExamError("作答记录不存在。")
    if attempt.status == "graded":
        return json.loads(attempt.report_json or "{}")
    if attempt.status == "grading":
        # 幂等：已经交卷后重复提交/断网重发不覆盖答案；任务丢失时重新拉起。
        if not _grading_active(attempt_id):
            _schedule_grading_task(
                attempt_id, grade_submitted_attempt(attempt_id)
            )
        return json.loads(attempt.report_json or "{}")

    await save_answers(db, attempt_id, answers)
    attempt = await db.get(Attempt, attempt_id)
    if attempt is None:
        raise ExamError("作答记录不存在。")
    attempt.status = "grading"
    attempt.submitted_at = utcnow()
    attempt.grading_attempts = 0
    attempt.grading_error_kind = ""
    attempt.grading_error = ""
    await db.commit()

    _schedule_grading_task(attempt_id, grade_submitted_attempt(attempt_id))
    return {}


async def retry_attempt_grading(db: AsyncSession, attempt_id: str) -> Attempt:
    attempt = await db.get(Attempt, attempt_id)
    if attempt is None:
        raise ExamError("作答记录不存在。")
    if attempt.status == "graded":
        return attempt
    if attempt.status == "grading":
        if not _grading_active(attempt_id):
            _schedule_grading_task(
                attempt_id, grade_submitted_attempt(attempt_id)
            )
        return attempt
    if attempt.status != "grading_failed":
        raise ExamError("这份作答还没有交卷，不能批改。")
    attempt.status = "grading"
    attempt.grading_attempts = 0
    attempt.grading_error_kind = ""
    attempt.grading_error = ""
    await db.commit()
    _schedule_grading_task(attempt_id, grade_submitted_attempt(attempt_id))
    return attempt


async def grade_submitted_attempt(attempt_id: str) -> None:
    """后台批改：判分、写报告、发通知；临时错误自动退避重试。"""
    from app.db.session import SessionLocal

    async with SessionLocal() as db:
        attempt = await db.get(Attempt, attempt_id)
        if attempt is None or attempt.status != "grading":
            return
        total_attempts = len(GRADING_RETRY_DELAYS) + 1
        for slot in range(total_attempts):
            attempt = await db.get(Attempt, attempt_id)
            if attempt is None or attempt.status != "grading":
                return
            attempt.grading_attempts = (attempt.grading_attempts or 0) + 1
            attempt.grading_error_kind = ""
            await db.commit()
            try:
                exam = await db.get(Exam, attempt.exam_id)
                if exam is None:
                    raise ExamError("试卷不存在。")

                rows = (
                    await db.execute(
                        select(ExamQuestion, Question)
                        .join(
                            Question, ExamQuestion.question_id == Question.id
                        )
                        .where(ExamQuestion.exam_id == attempt.exam_id)
                        .order_by(ExamQuestion.order_index)
                    )
                ).all()
                answer_rows = (
                    await db.execute(
                        select(Answer).where(Answer.attempt_id == attempt.id)
                    )
                ).scalars().all()

                report = await grade_attempt(
                    db,
                    attempt,
                    exam,
                    rows,
                    list(answer_rows),
                    enrich=False,
                    commit=False,
                )
                attempt.status = "graded"
                attempt.score = float(report["score"])
                attempt.total_score = float(report["total_score"])
                attempt.report_json = json.dumps(report, ensure_ascii=False)
                attempt.grading_error_kind = ""
                attempt.grading_error = ""
                await db.commit()
                try:
                    await _notify_graded(db, attempt, exam)
                except Exception:
                    logger.exception(
                        "grading notification failed for attempt %s", attempt_id
                    )
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("grading failed for attempt %s", attempt_id)
                try:
                    await db.rollback()
                except Exception:
                    logger.warning("grading rollback failed", exc_info=True)
                attempt = await db.get(Attempt, attempt_id)
                if attempt is None or attempt.status == "graded":
                    return
                retryable = is_retryable_error(exc)
                message = error_text(exc)
                attempts = attempt.grading_attempts or 0
                if retryable and slot + 1 < total_attempts:
                    wait = GRADING_RETRY_DELAYS[slot]
                    attempt.status = "grading"
                    attempt.grading_error_kind = "transient"
                    attempt.grading_error = message
                    await db.commit()
                    if wait > 0:
                        await asyncio.sleep(wait)
                    continue
                if retryable and attempts < MAX_GRADING_ATTEMPTS:
                    attempt.status = "grading"
                    attempt.grading_error_kind = "transient"
                    attempt.grading_error = message
                    await db.commit()
                    return
                attempt.status = "grading_failed"
                attempt.grading_error_kind = (
                    "exhausted" if retryable else "permanent"
                )
                attempt.grading_error = message
                await db.commit()
                return


async def recover_grading_jobs() -> int:
    """恢复重启、崩溃或任务丢失后停在批改中的作答。"""
    from app.db.session import SessionLocal

    resumed: list[str] = []
    now = utcnow()
    async with SessionLocal() as db:
        attempts = list(
            (
                await db.execute(
                    select(Attempt).where(Attempt.status == "grading")
                )
            ).scalars()
        )
        for attempt in attempts:
            if _grading_active(attempt.id):
                continue
            attempts_count = attempt.grading_attempts or 0
            if attempt.grading_error_kind == "transient":
                delay = _grading_auto_retry_delay(attempts_count)
                if delay is None:
                    attempt.status = "grading_failed"
                    attempt.grading_error_kind = "exhausted"
                    continue
                updated = attempt.updated_at
                if updated.tzinfo is None:
                    updated = updated.replace(tzinfo=UTC)
                if (now - updated).total_seconds() < delay:
                    continue
            elif attempts_count >= MAX_GRADING_ATTEMPTS:
                attempt.status = "grading_failed"
                attempt.grading_error_kind = "exhausted"
                continue
            resumed.append(attempt.id)
        await db.commit()
    for attempt_id in resumed:
        _schedule_grading_task(attempt_id, grade_submitted_attempt(attempt_id))
    return len(resumed)


async def grading_recovery_loop() -> None:
    while True:
        await asyncio.sleep(GRADING_RECOVERY_INTERVAL)
        try:
            await recover_grading_jobs()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("grading recovery scan failed")


async def _notify_graded(db: AsyncSession, attempt: Attempt, exam: Exam) -> None:
    """批改完成发一条通知，学生从通知点进去看报告。"""
    from app.services.notifications import _create_once

    # 直接从报告取分：attempt 上的 score 列在某些路径下可能还没刷新
    score = 0.0
    total = 0.0
    warning = ""
    try:
        report = json.loads(attempt.report_json or "{}")
        score = float(report.get("score") or 0)
        total = float(report.get("total_score") or 0)
        ungradable = int(report.get("ungradable_count") or 0)
        if ungradable:
            warning = f"（{ungradable} 道题缺少有效答案，未计入）"
    except (json.JSONDecodeError, TypeError, ValueError):
        pass

    await _create_once(
        db,
        user_id=attempt.user_id,
        notification_type="exam_graded",
        title="批改完成",
        body=(
            f"《{exam.title}》已批改：{score:.0f}/{total:.0f} 分{warning}。"
            "点这里查看得分，并按题生成错题解析。"
        ),
        dedupe_key=f"graded:{attempt.id}",
        link=f"/exams/{exam.id}/report/{attempt.id}",
    )
    await db.commit()
    return report


async def get_attempt_state(
    db: AsyncSession, attempt_id: str, *, user_id: str | None = None
) -> dict:
    attempt = await db.get(Attempt, attempt_id)
    if attempt is None or (user_id is not None and attempt.user_id != user_id):
        raise ExamError("作答记录不存在。")
    exam = await db.get(Exam, attempt.exam_id)
    if exam is None:
        raise ExamError("试卷不存在。")

    if attempt.status == "graded":
        return {
            "attempt_id": attempt.id,
            "status": attempt.status,
            "report": await get_report(db, attempt.id),
        }

    return {
        "attempt_id": attempt.id,
        "status": attempt.status,
        "started_at": attempt.started_at.isoformat(),
        **timer_state(attempt, exam.duration_minutes, _aware(attempt.submitted_at) or utcnow()),
        "exam": await get_exam_take(db, exam.id),
        "answers": await _load_answers(db, attempt.id),
    }


async def get_report(db: AsyncSession, attempt_id: str) -> dict:
    attempt = await db.get(Attempt, attempt_id)
    if attempt is None:
        raise ExamError("作答记录不存在。")
    if attempt.status == "grading":
        return {"status": "grading", "attempt_id": attempt_id}
    if attempt.status == "grading_failed":
        error = (attempt.grading_error or "").strip()[:200]
        return {
            "status": "failed",
            "attempt_id": attempt_id,
            "message": (
                f"批改失败了：{error}。可以重试批改。"
                if error
                else "批改失败了。可以重试批改。"
            ),
        }
    if attempt.status != "graded":
        raise ExamError("试卷还没有交卷。")
    report = json.loads(attempt.report_json or "{}")
    from app.exams.reviews import attach_reviews

    await attach_reviews(db, attempt, report)
    exam = await db.get(Exam, attempt.exam_id)
    set_id = json.loads(exam.config_json or "{}").get("paper_set_id") if exam else None
    paper_set = await db.get(PaperSet, set_id) if set_id else None
    if paper_set and paper_set.answer_evidence_json:
        evidence = json.loads(paper_set.answer_evidence_json)
        for feedback in report.get("questions", []):
            item = evidence.get(str(feedback.get("question_no")), {})
            correct = feedback.get("correct_answer")
            if isinstance(correct, list):
                correct = "".join(correct)
            if item.get("value") != normalize_answer_letters(correct):
                continue
            page = item.get("explanation_page") or item.get("page")
            if type(page) is int and page > 0:
                feedback["original_answer_source"] = {
                    "page": page,
                    "url": f"/api/materials/{paper_set.material_id}/page-images/{page}",
                    "has_explanation": bool(item.get("explanation_page")),
                }
    report["status"] = "graded"
    report["attempt_id"] = attempt_id
    return report


async def list_attempts(
    db: AsyncSession, user_id: str, limit: int = 20, *, exam_id: str | None = None
) -> list[dict]:
    statement = (
        select(Attempt, Exam)
        .join(Exam, Attempt.exam_id == Exam.id)
        .where(Attempt.user_id == user_id)
    )
    if exam_id is not None:
        statement = statement.where(Attempt.exam_id == exam_id)
    rows = (
        await db.execute(
            statement.order_by(Attempt.created_at.desc()).limit(limit)
        )
    ).all()
    return [
        {
            "id": attempt.id,
            "exam_id": attempt.exam_id,
            "exam_title": exam.title,
            "status": attempt.status,
            "score": attempt.score,
            "total_score": attempt.total_score,
            "started_at": attempt.started_at.isoformat(),
            "submitted_at": (
                attempt.submitted_at.isoformat() if attempt.submitted_at else None
            ),
        }
        for attempt, exam in rows
    ]


async def get_latest_attempt_report(
    db: AsyncSession, user_id: str, attempt_id: str = ""
) -> dict:
    """读取已批改试卷的报告。

    学生从报告页跳过来时带着 attempt_id，直接读那一份；否则取最近一次。
    """
    if attempt_id:
        row = (
            await db.execute(
                select(Attempt)
                .where(
                    Attempt.id == attempt_id,
                    Attempt.user_id == user_id,
                    Attempt.status == "graded",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is not None:
            return {
                "status": "success",
                "attempt_id": row.id,
                "report": await get_report(db, row.id),
            }

        return {"status": "empty", "report": None, "message": "找不到指定的已批改答卷。"}

    row = (
        await db.execute(
            select(Attempt, Exam)
            .join(Exam, Attempt.exam_id == Exam.id)
            .where(Attempt.user_id == user_id, Attempt.status == "graded")
            .order_by(Attempt.submitted_at.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        return {"status": "empty", "report": None}
    attempt, _exam = row
    return {
        "status": "success",
        "attempt_id": attempt.id,
        "report": await get_report(db, attempt.id),
    }
