"""Exam generation and grading tools for the chat agents."""

import json
import uuid

from google.adk.tools import ToolContext
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.db.models import Exam
from app.db.session import SessionLocal
from app.exams.service import (
    ExamError,
)
from app.exams.service import (
    generate_exam as create_exam,
)
from app.exams.service import (
    get_latest_attempt_report as latest_report,
)
from app.schemas.exams import ExamGenerateRequest
from app.services.settings_service import load_llm_settings

DIFFICULTY_LABELS = {
    "easy": "简单",
    "medium": "中等",
    "hard": "困难",
    "mixed": "混合",
}


async def generate_exam(
    subject: str,
    module: str,
    question_count: int,
    minutes: int,
    difficulty: str,
    tool_context: ToolContext,
    ai_count: int = 0,
    tags: list[str] | None = None,
) -> dict:
    """Generate a real exam from the question bank and return an exam card.

    Args:
        subject: "行测" or "申论".
        module: Module name such as "资料分析".
        question_count: Number of questions, 1-60.
        minutes: Time limit in minutes.
        difficulty: "easy", "medium", "hard", or "mixed".
        ai_count: How many questions should be collected from web search results,
            0-30. Use 0 unless the student explicitly asks for AI 网上选题.
        tags: Optional fine-grained question tags from the question bank,
            e.g. ["牛吃草", "概率问题"]. Only pass tags the student named.
    """
    user_id = tool_context.state.get("user_id", "local-user")
    write_key = (
        tool_context.state.get("temp:exam_write_key")
        if tool_context.agent_name == "counselor" else None
    )
    exam_id = None
    if write_key:
        try:
            ExamGenerateRequest(
                subject=subject, module=module, question_count=question_count,
                duration_minutes=minutes, difficulty=difficulty, ai_count=ai_count,
                tags=tags or [],
            )
        except ValidationError:
            return {"status": "error", "message": "组卷参数无效，请检查题量、时长和难度。"}
        modules = {
            "行测": {"资料分析", "言语理解与表达", "数量关系", "判断推理", "常识判断"},
            "申论": {"归纳概括", "综合分析", "提出对策", "文章写作"},
        }
        if module not in modules.get(subject, ()) or any(len(tag) > 64 for tag in (tags or [])):
            return {"status": "error", "message": "请指定有效的科目、模块和题型。"}
        if ai_count:
            return {"status": "error", "message": "单助手试点支持题库组卷，请将网上选题数设为零。"}
        exam_id = uuid.uuid5(uuid.NAMESPACE_URL, f"kaogong:exam:{user_id}:{write_key}").hex

    async with SessionLocal() as db:
        exam = await db.get(Exam, exam_id) if exam_id else None
        if exam is None:
            llm = await load_llm_settings(db)
            try:
                exam = await create_exam(
                    db, subject, module, question_count, minutes, difficulty,
                    ai_count=ai_count, llm=llm, user_id=user_id, tags=tags, exam_id=exam_id,
                )
            except ExamError as exc:
                return {"status": "error", "message": str(exc)}
            except IntegrityError:
                await db.rollback()
                exam = await db.get(Exam, exam_id) if exam_id else None
                if exam is None:
                    raise

    try:
        blueprint = json.loads(exam.blueprint_json or "{}")
    except json.JSONDecodeError:
        blueprint = {}
    warning = str(
        blueprint.get("warning") or blueprint.get("ai_warning") or ""
    )
    message = "试卷已生成，点击卡片开始考试。"
    if warning:
        message = f"{message}（{warning}）"

    return {
        "status": "success",
        "exam_id": exam.id,
        "title": exam.title,
        "message": message,
        "ui": {
            "type": "exam_card",
            "exam_id": exam.id,
            "title": exam.title,
            "subtitle": (
                f"{exam.question_count} 题 · {exam.duration_minutes} 分钟 · "
                f"{DIFFICULTY_LABELS.get(exam.difficulty, exam.difficulty)}"
            ),
            "questions": exam.question_count,
            "duration_minutes": exam.duration_minutes,
            "subject": exam.subject,
            "module": exam.module,
            "difficulty": exam.difficulty,
            "ai_generated": int(blueprint.get("ai_generated") or 0),
            "warning": warning,
        },
    }


async def get_latest_attempt_report(tool_context: ToolContext) -> dict:
    """Return the graded attempt report the student is looking at.

    学生从报告页进入对话时，会话里带了 attempt_id，优先读那一份；
    否则取最近一次已批改试卷。没有记录时返回 empty，不要编造分数。
    """
    user_id = tool_context.state.get("user_id", "local-user")
    attempt_id = tool_context.state.get("active_attempt_id", "")
    async with SessionLocal() as db:
        return await latest_report(db, user_id, attempt_id)
